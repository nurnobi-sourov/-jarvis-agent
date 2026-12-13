"""Agent tools. Safe by default: no shell/command execution in v1."""
import asyncio
import ipaddress
import uuid
import re
import socket
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx

from . import config, db, news

MAX_TOOL_OUTPUT = 6000

# Long-term memory (phase 3). The browser's localStorage copy is the durable
# one on free hosting (no persistent disk); the server only receives the
# entries per session to inject into the prompt, and mirrors new ones into
# the second-brain notes as a secondary copy.
MAX_MEMORIES = 100
MAX_MEMORY_CHARS = 500
MAX_MEMORY_CONTEXT_CHARS = 6000
MEMORY_CATEGORIES = ("fact", "preference", "project", "decision", "person", "other")


def _truncate(text: str) -> str:
    return text if len(text) <= MAX_TOOL_OUTPUT else text[:MAX_TOOL_OUTPUT] + "\n...[truncated]"


# ---- individual tools ----------------------------------------------------
def get_current_time() -> str:
    tz = ZoneInfo(config.timezone_name())
    now = datetime.now(tz)
    return now.strftime(f"%A, %d %B %Y, %I:%M %p ({config.timezone_name()})")


def list_todos() -> str:
    todos = db.list_todos()
    if not todos:
        return "The to-do list is empty."
    return "\n".join(
        f"[{'x' if t['done'] else ' '}] #{t['id']} {t['title']}" for t in todos
    )


def add_todo(title: str) -> str:
    todo = db.add_todo(title)
    return f"Added to-do #{todo['id']}: {todo['title']}"


def complete_todo(todo_id: int) -> str:
    todo = db.update_todo(int(todo_id), done=True)
    return f"Completed: {todo['title']}" if todo else f"No to-do with id {todo_id}."


def delete_todo(todo_id: int) -> str:
    return "Deleted." if db.delete_todo(int(todo_id)) else f"No to-do with id {todo_id}."


async def get_news(category: str = "all", limit: int = 10) -> str:
    result = await news.fetch_news(category if category in ("bangladesh", "world") else "all", per_feed=5)
    items = result["items"][: max(1, min(int(limit), 25))]
    if not items:
        return "Could not fetch news right now. Errors: " + "; ".join(result["errors"])
    lines = [f"- [{i['source']}] {i['title']}" + (f" — {i['summary']}" if i["summary"] else "") for i in items]
    return _truncate("\n".join(lines))


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "svg"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "svg") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data.strip())


def _is_public_url(url: str) -> tuple[bool, str]:
    """Basic SSRF guard: http(s) only, no localhost / private / metadata IPs."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Only http:// and https:// URLs are allowed."
    host = parsed.hostname.lower()
    if host in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        return False, "That host is not allowed."
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False, "Could not resolve that host."
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False, "That URL points to a private address and is blocked."
    return True, ""


def validate_open_url(url: str) -> tuple[bool, str]:
    """Validate a URL Jarvis may ask the user's browser to open.

    Unlike fetch_url this is not an SSRF surface (the server never fetches
    it; the user's own browser opens it), so localhost/private pages the
    owner runs themselves are fine. Only http(s), no embedded credentials.
    Returns (True, cleaned_url) or (False, reason).
    """
    url = (url or "").strip()
    if not url or len(url) > 2000 or any(ord(c) < 33 for c in url):
        return False, "That URL is empty, too long, or contains spaces/control characters."
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Only http:// and https:// URLs can be opened."
    if parsed.username or parsed.password:
        return False, "URLs with embedded credentials are not allowed."
    return True, url


def open_url(url: str, title: str = "") -> str:
    ok, cleaned_or_reason = validate_open_url(url)
    if not ok:
        return f"Could not open that page: {cleaned_or_reason}"
    label = (title or "").strip() or cleaned_or_reason
    return (f"Opening {label} ({cleaned_or_reason}) in the owner's browser. "
            "A clickable card is shown in the dashboard; if the browser "
            "blocked the pop-up, tell the owner to tap that card.")


async def fetch_url(url: str) -> str:
    ok, reason = await asyncio.to_thread(_is_public_url, url)
    if not ok:
        return f"Blocked: {reason}"
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=15, trust_env=False) as client:
            resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0 (compatible; JarvisAgent/0.1)"})
            resp.raise_for_status()
    except Exception as exc:
        return "ওই page-টা এখন খোলা যাচ্ছে না। একটু পরে আবার চেষ্টা করতে বলো।"
    # Re-check the final URL after redirects.
    ok, reason = await asyncio.to_thread(_is_public_url, str(resp.url))
    if not ok:
        return f"Blocked after redirect: {reason}"
    content_type = resp.headers.get("content-type", "")
    body = resp.text[:400_000]
    if "html" in content_type:
        parser = _TextExtractor()
        parser.feed(body)
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(parser.parts))
    else:
        text = body
    return _truncate(text.strip() or "(page had no readable text)")


def notes_dir():
    d = config.data_dir() / "notes"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_note_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9 _-]", "", name or "memory").strip().replace(" ", "-")
    return (name[:60] or "memory") + ".md"


def list_notes() -> str:
    files = sorted(notes_dir().glob("*.md"))
    if not files:
        return "এখনো কোনো note নেই।"
    return "\n".join(f"- {f.stem}" for f in files)


def read_notes(name: str = "memory") -> str:
    path = notes_dir() / _safe_note_name(name)
    if not path.exists():
        # Back-compat: early prototype kept one notes.md in the data dir.
        legacy = config.data_dir() / "notes.md"
        if name in ("memory", "") and legacy.exists():
            return _truncate(legacy.read_text(encoding="utf-8", errors="replace"))
        return "ওই নামে এখনো কোনো note নেই — নতুন করে মনে রাখতে বললেই তৈরি হয়ে যাবে।"
    return _truncate(path.read_text(encoding="utf-8", errors="replace"))


def append_note(text: str, name: str = "memory") -> str:
    path = notes_dir() / _safe_note_name(name)
    stamp = datetime.now(ZoneInfo(config.timezone_name())).strftime("%Y-%m-%d %H:%M")
    with path.open("a", encoding="utf-8") as f:
        f.write(f"\n- [{stamp}] {text.strip()}\n")
    return f"Saved to note '{path.stem}'."


# ---- long-term memory ------------------------------------------------------
def clean_memory_text(text: object) -> str:
    """One memory entry: single line, no control chars, capped length."""
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    cleaned = "".join(ch for ch in cleaned if ord(ch) >= 32)
    return cleaned[:MAX_MEMORY_CHARS].strip()


def make_memory_entry(text: object, category: object = "fact") -> dict | None:
    cleaned = clean_memory_text(text)
    if not cleaned:
        return None
    cat = str(category or "fact").strip().lower()
    if cat not in MEMORY_CATEGORIES:
        cat = "other"
    return {
        "id": uuid.uuid4().hex[:12],
        "text": cleaned,
        "category": cat,
        "created_at": datetime.now(ZoneInfo(config.timezone_name())).isoformat(timespec="seconds"),
    }


def sanitize_memories(raw: object) -> list[dict]:
    """Validate memory entries sent by the browser. Never trust them raw:
    cap count/length, drop junk and exact duplicates (case-insensitive)."""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            text, category = item.get("text"), item.get("category", "fact")
            entry_id, created = item.get("id"), item.get("created_at")
        elif isinstance(item, str):
            text, category, entry_id, created = item, "fact", None, None
        else:
            continue
        entry = make_memory_entry(text, category)
        if entry is None:
            continue
        key = entry["text"].lower()
        if key in seen:
            continue
        seen.add(key)
        if isinstance(entry_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", entry_id):
            entry["id"] = entry_id
        if isinstance(created, str) and len(created) <= 40:
            entry["created_at"] = created
        out.append(entry)
        if len(out) >= MAX_MEMORIES:
            break
    return out


def memory_context(memories: list[dict] | None) -> str:
    """Prompt block with everything Jarvis remembers about the owner."""
    entries = sanitize_memories(memories or [])
    if not entries:
        return (
            "Long-term memory: nothing saved yet. When the owner shares "
            "important facts, preferences, decisions, people, or ongoing "
            "projects, save them with the remember tool so future "
            "conversations feel continuous."
        )
    lines, total = [], 0
    for e in entries:
        line = f"- [{e['category']}] {e['text']}"
        if total + len(line) > MAX_MEMORY_CONTEXT_CHARS:
            lines.append("- (older memories omitted for space)")
            break
        lines.append(line)
        total += len(line)
    return (
        "Long-term memory — things you remember about your owner from "
        "earlier conversations:\n" + "\n".join(lines) + "\n"
        "Use this naturally: greet them with relevant context when it fits "
        "(e.g. ask how an ongoing project is going), prefer their saved "
        "preferences without being asked again, and never recite the whole "
        "list unprompted. If a memory seems outdated, gently confirm."
    )


MEMORY_INSTRUCTION = (
    "Memory: proactively call the remember tool whenever the owner shares "
    "something worth keeping across conversations — their name, family, "
    "work, preferences (language, voice, style), decisions, ongoing "
    "projects and their status, important dates, likes/dislikes. Also "
    "remember when they explicitly say 'মনে রাখো' / 'remember this'. Do "
    "not save trivial chatter, one-off questions, passwords, API keys, or "
    "anything secret. One clear fact per remember call, written so it "
    "still makes sense months later."
)


def remember_fact(text: object, category: object = "fact") -> dict | None:
    """Create a memory entry and mirror it into the second-brain notes.
    Returns the entry (the browser stores it in localStorage), or None."""
    entry = make_memory_entry(text, category)
    if entry is None:
        return None
    try:
        append_note(f"[{entry['category']}] {entry['text']}", "memory")
    except Exception:
        pass  # browser copy is primary; notes mirror is best-effort
    return entry


# ---- tool registry for the LLM -------------------------------------------
def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


def tool_definitions() -> list[dict]:
    tools = [
        _fn("get_current_time", "Get the current date and time in the user's timezone.", {}, []),
        _fn("list_todos", "List the user's to-dos with their ids and done status.", {}, []),
        _fn("add_todo", "Add a new to-do for the user.", {"title": {"type": "string"}}, ["title"]),
        _fn("complete_todo", "Mark a to-do as done by its id.", {"todo_id": {"type": "integer"}}, ["todo_id"]),
        _fn("delete_todo", "Delete a to-do by its id.", {"todo_id": {"type": "integer"}}, ["todo_id"]),
        _fn(
            "get_news",
            "Fetch latest news headlines from free RSS feeds.",
            {
                "category": {"type": "string", "enum": ["bangladesh", "world", "all"]},
                "limit": {"type": "integer"},
            },
            [],
        ),
        _fn("fetch_url", "Fetch a public web page and return its readable text.", {"url": {"type": "string"}}, ["url"]),
        _fn("open_url",
            "Open a web page in the user's own browser (e.g. YouTube, a search, "
            "a site they named). Use when they ask to open/show a page. "
            "Give the full https:// URL and a short title.",
            {"url": {"type": "string"}, "title": {"type": "string"}}, ["url"]),
        _fn("list_notes", "List the user's second-brain note files.", {}, []),
        _fn("read_notes", "Read a second-brain note (default: memory).",
            {"name": {"type": "string"}}, []),
        _fn("append_note", "Save a note or fact to remember for later.",
            {"text": {"type": "string"}, "name": {"type": "string"}}, ["text"]),
        _fn("remember",
            "Save an important fact about the owner to long-term memory so "
            "future conversations remember it: preferences, decisions, "
            "people, ongoing projects, important dates. One clear fact "
            "per call. Never save passwords or API keys.",
            {"text": {"type": "string"},
             "category": {"type": "string", "enum": list(MEMORY_CATEGORIES)}},
            ["text"]),
    ]
    return tools


async def execute(name: str, args: dict) -> str:
    try:
        if name == "get_current_time":
            return get_current_time()
        if name == "list_todos":
            return list_todos()
        if name == "add_todo":
            return add_todo(str(args.get("title", "")))
        if name == "complete_todo":
            return complete_todo(int(args.get("todo_id", 0)))
        if name == "delete_todo":
            return delete_todo(int(args.get("todo_id", 0)))
        if name == "get_news":
            return await get_news(str(args.get("category", "all")), int(args.get("limit", 10)))
        if name == "fetch_url":
            return await fetch_url(str(args.get("url", "")))
        if name == "open_url":
            return open_url(str(args.get("url", "")), str(args.get("title", "") or ""))
        if name == "list_notes":
            return list_notes()
        if name == "read_notes":
            return read_notes(str(args.get("name", "memory") or "memory"))
        if name == "remember":
            entry = remember_fact(args.get("text", ""), args.get("category", "fact"))
            if entry is None:
                return "Nothing to remember (empty text)."
            return f"Remembered [{entry['category']}]: {entry['text']}"
        if name == "append_note":
            return append_note(str(args.get("text", "")), str(args.get("name", "memory") or "memory"))
        return f"Unknown or disabled tool: {name}"
    except Exception as exc:
        return f"Tool error ({name}): {type(exc).__name__}: {exc}"
