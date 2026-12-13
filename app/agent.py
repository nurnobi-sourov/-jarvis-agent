"""The Jarvis brain: an LLM tool-calling loop over any OpenAI-compatible API.

Works with OpenRouter, OpenAI, Gemini's OpenAI-compatible endpoint, and most
free/cheap providers that expose POST {base_url}/chat/completions.
Keys come from server env vars only (LLM_API_KEY, or GEMINI_API_KEY for Gemini).
"""
import json

import httpx

from . import config, db, tools

MAX_STEPS = 6

def system_prompt(language: str, memories: list | None = None) -> str:
    return f"""You are Jarvis, a friendly personal AI assistant for your owner in Dhaka, Bangladesh.
You can use tools to manage to-dos, fetch news, read web pages, open web
pages in the user's browser (open_url, e.g. "YouTube open করো"), and read/save
second-brain notes, and long-term memory (the remember tool). Check your
notes when the user refers to something from before.
{tools.memory_context(memories)}
{tools.MEMORY_INSTRUCTION} You cannot see the user's screen in text
chat; if they want screen guidance, tell them to use voice + the
"Share screen / স্ক্রিন দেখান" button in the dashboard.
Rules:
- Actually use tools when the user asks for news, to-dos, the time, notes, or a web page. Do not pretend.
- After using tools, summarize the result clearly and briefly.
- {config.language_instruction(language)}
- If a tool fails, say so honestly and suggest what to try next.
- Never invent news headlines; only report what the news tool returned.
- Safety: there is no shell access. For anything destructive or irreversible
  (deleting many to-dos, overwriting notes), ask first and wait for a yes.
"""


SETUP_MESSAGE = (
    "I am awake, but my brain is not connected yet. 🙂\n\n"
    "No API key is configured on the server. To switch me on:\n"
    "1. Get a free key: Google AI Studio (Gemini, also powers my voice) or OpenRouter.\n"
    "2. Set `GEMINI_API_KEY` (and/or `LLM_API_KEY` for OpenRouter/OpenAI) where this app is hosted.\n"
    "3. Restart the app, then pick the provider and model in Settings below.\n\n"
    "Meanwhile, your to-do list and the news panel work without any API key."
)


async def run_agent(user_message: str, memories: list | None = None) -> dict:
    """Returns {reply, status, tools_used, actions}. Never raises for
    config problems. actions = browser side-effects for the frontend,
    e.g. {"type": "open_url", "url": ..., "title": ...}."""
    settings = db.get_settings()
    api_key = config.llm_api_key(settings["provider"])
    if not api_key or not settings["base_url"] or not settings["model"]:
        return {"reply": SETUP_MESSAGE, "status": "setup_needed",
                "tools_used": [], "actions": []}

    history = [
        {"role": m["role"], "content": m["content"]}
        for m in db.list_messages(limit=20)
        if m["role"] in ("user", "assistant")
    ]
    messages = [{"role": "system", "content": system_prompt(
        settings.get("language", "auto"), memories)}] + history
    # The current user message was already saved before this call; avoid dupes.
    if not history or history[-1] != {"role": "user", "content": user_message}:
        messages.append({"role": "user", "content": user_message})

    url = settings["base_url"].rstrip("/") + "/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        # OpenRouter likes these; other providers ignore them.
        "HTTP-Referer": "https://jarvis.local",
        "X-Title": "Personal Jarvis",
    }
    tools_used: list[str] = []
    actions: list[dict] = []

    async with httpx.AsyncClient(timeout=90, trust_env=False) as client:
        for _ in range(MAX_STEPS):
            payload = {
                "model": settings["model"],
                "messages": messages,
                "tools": tools.tool_definitions(),
                "tool_choice": "auto",
            }
            try:
                resp = await client.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                return {
                    "reply": f"I could not reach the AI provider ({type(exc).__name__}). "
                             "Check the base URL in Settings and your internet connection.",
                    "status": "error", "tools_used": tools_used, "actions": actions,
                }
            if resp.status_code != 200:
                detail = resp.text[:400]
                hint = ""
                if resp.status_code in (401, 403):
                    hint = " Your API key may be wrong or missing permission for this model."
                elif resp.status_code == 404:
                    hint = " The model name or base URL may be wrong — check Settings."
                elif resp.status_code == 429:
                    hint = " Rate limit hit — free models do this often; wait a bit or switch model."
                return {
                    "reply": f"The AI provider returned an error ({resp.status_code}).{hint}\n\n{detail}",
                    "status": "error", "tools_used": tools_used, "actions": actions,
                }

            try:
                choice = resp.json()["choices"][0]["message"]
            except (ValueError, KeyError, IndexError, TypeError):
                return {
                    "reply": "The AI provider sent a reply I could not understand. "
                             "Try another model in Settings.",
                    "status": "error", "tools_used": tools_used, "actions": actions,
                }

            tool_calls = choice.get("tool_calls") or []
            if not tool_calls:
                return {
                    "reply": (choice.get("content") or "").strip() or "(empty reply)",
                    "status": "done", "tools_used": tools_used,
                    "actions": actions,
                }

            messages.append(
                {"role": "assistant", "content": choice.get("content") or "", "tool_calls": tool_calls}
            )
            for call in tool_calls:
                fn = call.get("function", {})
                name = fn.get("name", "")
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                except ValueError:
                    args = {}
                args = args if isinstance(args, dict) else {}
                if name == "remember":
                    entry = tools.remember_fact(args.get("text", ""),
                                                args.get("category", "fact"))
                    if entry is not None:
                        actions.append({"type": "remember", "memory": entry})
                        result = f"Remembered [{entry['category']}]: {entry['text']}"
                        tools_used.append(name)
                        messages.append(
                            {"role": "tool", "tool_call_id": call.get("id", name),
                             "content": result})
                        continue
                if name == "open_url":
                    ok, cleaned = tools.validate_open_url(str(args.get("url", "")))
                    if ok:
                        actions.append({
                            "type": "open_url", "url": cleaned,
                            "title": str(args.get("title", "") or cleaned)[:120],
                        })
                result = await tools.execute(name, args)
                tools_used.append(name)
                messages.append(
                    {"role": "tool", "tool_call_id": call.get("id", name), "content": result}
                )

    return {
        "reply": "I used several tools but could not finish in time. Please ask again, maybe in smaller steps.",
        "status": "error", "tools_used": tools_used, "actions": actions,
    }
