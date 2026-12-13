"""Gemini Live voice proxy.

Browser <-> this server (WebSocket, session-cookie auth) <-> Gemini Live API.

The Gemini API key stays on the server; the browser only ever talks to us.
Protocol verified against Google's official Live API WebSocket guide
(December 2026):
- Upstream: wss://generativelanguage.googleapis.com/ws/
  google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent?key=...
- First frame must be {"setup": {...}}; wait for setupComplete.
- Audio in: realtimeInput.audio, raw 16-bit PCM mono 16 kHz, base64,
  mimeType "audio/pcm;rate=16000". Audio out: serverContent.modelTurn parts
  inlineData, raw 16-bit PCM mono 24 kHz, base64.
- Screen share in: realtimeInput.video, individual JPEG frames, base64,
  mimeType "image/jpeg" (verified against Google's Live API WebSocket
  guide). Browser sends ~1 fps, max ~1280px wide; server drops oversized
  or too-frequent frames.
- Voice: generationConfig.speechConfig.voiceConfig.prebuiltVoiceConfig.voiceName
- Language: generationConfig.speechConfig.languageCode (BCP-47; bn-BD and
  en-US are supported). Native-audio models may reject an explicit code, so
  if setup fails we retry once without it and rely on system instructions.
- Tools: setup.tools[].functionDeclarations; model sends toolCall, we reply
  with toolResponse.functionResponses.
- Interruption: serverContent.interrupted -> tell the browser to flush audio.
- Long sessions: sessionResumption + contextWindowCompression; on goAway we
  reconnect with the resumption handle.
- 120 s client-inactivity timeout upstream: the browser streams mic audio
  continuously during a session, which keeps it alive.

Browser protocol (ours):
- Client -> server: binary frames = PCM16 16 kHz mic chunks;
  JSON {"type":"text","text":...} typed input;
  JSON {"type":"audio_end"} when the mic stops;
  JSON {"type":"screen_frame","data":<base64 JPEG>} screen-share frames;
  JSON {"type":"screen_state","on":bool} when sharing starts/stops.
- Client -> server, first frame: JSON {"type":"memories","memories":[...]}
  long-term memory from the browser's localStorage, injected into the
  system instruction (free hosting has no persistent disk, so the
  browser copy is the durable one). Later {"type":"memory_update",
  "memory":{...}} adds one mid-session.
- Server -> client: binary frames = PCM16 24 kHz speech;
  JSON events: ready / transcript / interrupted / turn_complete / tool /
  open_url / remember / error / closed.
"""
import asyncio
import base64
import binascii
import json
import time

import websockets
from fastapi import WebSocket, WebSocketDisconnect

from . import config, db, tools

UPSTREAM = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)

SYSTEM_INSTRUCTION = """You are Jarvis, a warm, capable personal AI assistant
for your owner in Dhaka, Bangladesh. You are speaking out loud, so keep
answers natural and fairly brief unless asked for detail. You can use tools:
manage to-dos, fetch Bangladesh/world news, read web pages, check the time,
and read/save second-brain notes.
{memory}
{memory_instruction}
Greet the owner warmly, using remembered context when it fits naturally.
You can also open web pages in the owner's browser with the open_url tool
(e.g. when they say "YouTube open করো" / "open YouTube").
Screen sharing: the owner can share their screen from the dashboard
("Share screen / স্ক্রিন দেখান" button). When screen frames are arriving you
CAN see their screen, including where their cursor is and what error or
page they are stuck on. Then guide them step by step, one small step at a
time, referencing exactly what is visible ("top-right-এ blue button-টা",
"the red error under the form"), and check what changed before the next
step. If you cannot see any screen, say so and ask them to tap the
"Share screen / স্ক্রিন দেখান" button in the dashboard first — never pretend
to see a screen that is not being shared.
Actually call tools instead of pretending. Never invent news headlines.
Safety: you have no shell and cannot move the owner's cursor, click, type,
or open desktop apps — you guide, they click. Opening a web page via
open_url is allowed. For destructive or irreversible actions, ask first
and wait for a yes. {language}"""


# Screen-share frame limits: browser sends ~1 fps JPEG, max ~1280px wide.
MAX_SCREEN_FRAME_BYTES = 512 * 1024
MIN_SCREEN_FRAME_INTERVAL = 0.7  # seconds; faster frames are dropped


def _screen_frame_message(data_b64: object) -> dict | None:
    """Validate a browser screen frame; return the Gemini realtimeInput
    message, or None to drop the frame (bad/oversized/not a JPEG)."""
    if not isinstance(data_b64, str) or not data_b64:
        return None
    if len(data_b64) > (MAX_SCREEN_FRAME_BYTES * 4 // 3 + 8):
        return None
    try:
        raw = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(raw) > MAX_SCREEN_FRAME_BYTES or not raw.startswith(b"\xff\xd8"):
        return None
    return {"realtimeInput": {"video": {
        "data": data_b64, "mimeType": "image/jpeg"}}}


def _gemini_tools() -> list[dict]:
    """Convert our OpenAI-style tool definitions to Gemini declarations."""
    type_map = {"string": "STRING", "integer": "INTEGER", "number": "NUMBER",
                "boolean": "BOOLEAN", "object": "OBJECT", "array": "ARRAY"}
    decls = []
    for t in tools.tool_definitions():
        fn = t["function"]
        params = fn.get("parameters") or {}
        props = {}
        for name, spec in (params.get("properties") or {}).items():
            prop = {"type": type_map.get(spec.get("type", "string"), "STRING")}
            if spec.get("enum"):
                prop["enum"] = spec["enum"]
            props[name] = prop
        decl = {"name": fn["name"], "description": fn.get("description", "")}
        if props:
            decl["parameters"] = {
                "type": "OBJECT",
                "properties": props,
                "required": params.get("required") or [],
            }
        decls.append(decl)
    return [{"functionDeclarations": decls}]


def _setup_message(settings: dict, resumption_handle: str | None,
                   include_language_code: bool = True,
                   memories: list | None = None) -> dict:
    language = settings.get("language", "auto")
    speech = {
        "voiceConfig": {
            "prebuiltVoiceConfig": {"voiceName": settings.get("voice_name") or "Kore"}
        }
    }
    code = config.LANGUAGES.get(language, {}).get("code", "")
    if code and include_language_code:
        speech["languageCode"] = code
    setup = {
        "model": f"models/{settings.get('live_model') or 'gemini-4-live'}",
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": speech,
        },
        "systemInstruction": {
            "parts": [{"text": SYSTEM_INSTRUCTION.format(
                language=config.language_instruction(language),
                memory=tools.memory_context(memories),
                memory_instruction=tools.MEMORY_INSTRUCTION)}]
        },
        "inputAudioTranscription": {},
        "outputAudioTranscription": {},
        "tools": _gemini_tools(),
        "contextWindowCompression": {"slidingWindow": {}},
        "sessionResumption": (
            {"handle": resumption_handle} if resumption_handle else {}
        ),
    }
    return {"setup": setup}


async def _send_json(ws: WebSocket, payload: dict) -> None:
    await ws.send_text(json.dumps(payload))


async def handle_voice(ws: WebSocket) -> None:
    """One browser voice session. Caller has already checked auth."""
    await ws.accept()
    if not config.gemini_api_key():
        await _send_json(ws, {
            "type": "error", "code": "no_gemini_key",
            "message": (
                "Voice is not connected yet: no GEMINI_API_KEY on the server. "
                "Get a free key from Google AI Studio (aistudio.google.com), "
                "set GEMINI_API_KEY where Jarvis is hosted, and restart. "
                "Text chat, to-dos and news work without it."
            ),
        })
        await ws.close(code=1008)
        return

    settings = db.get_settings()
    state = {"handle": None, "closed": False, "memories": []}
    # The browser sends its localStorage memories as the first frame so
    # they can be injected into the Gemini setup. Wait briefly for it;
    # older clients that never send it just start with empty memory.
    try:
        first = await asyncio.wait_for(ws.receive(), timeout=3)
        if first["type"] == "websocket.disconnect":
            return
        payload = json.loads(first.get("text") or "{}")
        if payload.get("type") == "memories":
            state["memories"] = tools.sanitize_memories(payload.get("memories"))
    except Exception:
        pass
    try:
        await _run_session(ws, settings, state)
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # never leak the key or stack to the browser
        try:
            await _send_json(ws, {
                "type": "error", "code": "voice_failed",
                "message": f"Voice session failed ({type(exc).__name__}). "
                           "Check the Gemini key, live model name in Settings, "
                           "and free-tier quota in Google AI Studio.",
            })
        except Exception:
            pass
    finally:
        try:
            await ws.close()
        except Exception:
            pass


async def _run_session(ws: WebSocket, settings: dict, state: dict) -> None:
    include_language_code = True
    reconnects = 0
    while not state["closed"]:
        url = f"{UPSTREAM}?key={config.gemini_api_key()}"
        try:
            upstream = await websockets.connect(url, max_size=8 * 1024 * 1024)
        except Exception:
            if include_language_code and settings.get("language") in ("bn", "en"):
                include_language_code = False
                continue
            raise
        async with upstream:
            await upstream.send(json.dumps(
                _setup_message(settings, state["handle"], include_language_code,
                               state.get("memories"))))
            # Wait for setupComplete (or an early close = setup rejected).
            try:
                first = await asyncio.wait_for(upstream.recv(), timeout=20)
            except Exception:
                if include_language_code and settings.get("language") in ("bn", "en"):
                    include_language_code = False
                    continue
                raise
            msg = json.loads(first)
            if "setupComplete" not in msg:
                # Unexpected first frame; treat as failure with same fallback.
                if include_language_code and settings.get("language") in ("bn", "en"):
                    include_language_code = False
                    continue
                raise RuntimeError("Gemini Live setup was not accepted")
            await _send_json(ws, {"type": "ready",
                                  "model": settings.get("live_model"),
                                  "voice": settings.get("voice_name"),
                                  "language": settings.get("language", "auto")})
            go_away = await _relay(ws, upstream, state)
            if not go_away or state["closed"]:
                return
            reconnects += 1
            if reconnects > 5:
                await _send_json(ws, {"type": "closed",
                                      "message": "Voice session ended (reconnect limit). Tap to talk again."})
                return
            await _send_json(ws, {"type": "reconnecting",
                                  "message": "Reconnecting voice session…"})


async def _relay(ws: WebSocket, upstream, state: dict) -> bool:
    """Relay both directions. Returns True if upstream asked us to reconnect."""
    go_away = asyncio.Event()
    last_screen_frame = 0.0

    async def browser_to_gemini():
        nonlocal last_screen_frame
        try:
            while True:
                frame = await ws.receive()
                if frame["type"] == "websocket.disconnect":
                    state["closed"] = True
                    return
                data = frame.get("bytes")
                if data:
                    await upstream.send(json.dumps({"realtimeInput": {"audio": {
                        "data": base64.b64encode(data).decode(),
                        "mimeType": "audio/pcm;rate=16000",
                    }}}))
                    continue
                text = frame.get("text")
                if not text:
                    continue
                try:
                    payload = json.loads(text)
                except ValueError:
                    continue
                if payload.get("type") == "text" and payload.get("text"):
                    await upstream.send(json.dumps(
                        {"realtimeInput": {"text": str(payload["text"])[:4000]}}))
                elif payload.get("type") == "screen_frame":
                    now = time.monotonic()
                    if now - last_screen_frame < MIN_SCREEN_FRAME_INTERVAL:
                        continue  # drop: upstream busy / client too fast
                    message = _screen_frame_message(payload.get("data"))
                    if message is not None:
                        last_screen_frame = now
                        await upstream.send(json.dumps(message))
                elif payload.get("type") == "screen_state":
                    note = (
                        "(System note: the owner just started sharing their "
                        "screen; you can now see it in the video frames. "
                        "Briefly confirm you can see their screen and ask "
                        "what they need help with.)"
                        if payload.get("on") else
                        "(System note: the owner stopped sharing their "
                        "screen; you can no longer see it.)"
                    )
                    await upstream.send(json.dumps(
                        {"realtimeInput": {"text": note}}))
                elif payload.get("type") == "memory_update":
                    entry = tools.make_memory_entry(
                        (payload.get("memory") or {}).get("text"),
                        (payload.get("memory") or {}).get("category", "fact"))
                    if entry is not None:
                        await upstream.send(json.dumps({"realtimeInput": {"text":
                            "(System note: the owner just saved a new memory: "
                            + entry["text"] + ")"}}))
                elif payload.get("type") == "audio_end":
                    await upstream.send(json.dumps(
                        {"realtimeInput": {"audioStreamEnd": True}}))
        except (WebSocketDisconnect, RuntimeError):
            state["closed"] = True
        except Exception:
            state["closed"] = True

    async def gemini_to_browser():
        try:
            async for raw in upstream:
                if isinstance(raw, bytes):
                    raw = raw.decode("utf-8", "replace")
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if "sessionResumptionUpdate" in msg:
                    handle = msg["sessionResumptionUpdate"].get("newHandle")
                    if handle:
                        state["handle"] = handle
                    continue
                if "goAway" in msg:
                    go_away.set()
                    return
                if "toolCall" in msg:
                    await _handle_tool_call(ws, upstream, msg["toolCall"])
                    continue
                content = msg.get("serverContent") or {}
                if content.get("interrupted"):
                    await _send_json(ws, {"type": "interrupted"})
                for who, key in (("user", "inputTranscription"),
                                 ("jarvis", "outputTranscription")):
                    transcript = (content.get(key) or {}).get("text")
                    if transcript:
                        await _send_json(ws, {"type": "transcript",
                                              "who": who, "text": transcript})
                for part in (content.get("modelTurn") or {}).get("parts") or []:
                    inline = part.get("inlineData") or {}
                    if inline.get("data"):
                        await ws.send_bytes(base64.b64decode(inline["data"]))
                    elif part.get("text"):
                        await _send_json(ws, {"type": "transcript",
                                              "who": "jarvis", "text": part["text"]})
                if content.get("turnComplete"):
                    await _send_json(ws, {"type": "turn_complete"})
        except Exception:
            pass

    tasks = [asyncio.create_task(browser_to_gemini()),
             asyncio.create_task(gemini_to_browser())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        # If Gemini ended first without goAway, the session is over.
        return go_away.is_set() and not state["closed"]
    finally:
        for t in tasks:
            t.cancel()


async def _handle_tool_call(ws: WebSocket, upstream, tool_call: dict) -> None:
    responses = []
    for call in tool_call.get("functionCalls") or []:
        name = call.get("name", "")
        args = call.get("args") or {}
        await _send_json(ws, {"type": "tool", "name": name})
        args = args if isinstance(args, dict) else {}
        if name == "remember":
            entry = tools.remember_fact(args.get("text", ""),
                                        args.get("category", "fact"))
            if entry is not None:
                # Browser persists it in localStorage (durable on free hosting).
                await _send_json(ws, {"type": "remember", "memory": entry})
                responses.append({
                    "name": name, "id": call.get("id", name),
                    "response": {"result":
                                 f"Remembered [{entry['category']}]: {entry['text']}"},
                })
                continue
        if name == "open_url":
            ok, cleaned = tools.validate_open_url(str(args.get("url", "")))
            if ok:
                await _send_json(ws, {
                    "type": "open_url", "url": cleaned,
                    "title": str(args.get("title", "") or cleaned)[:120],
                })
        result = await tools.execute(name, args)
        responses.append({
            "name": name,
            "id": call.get("id", name),
            "response": {"result": result},
        })
    if responses:
        await upstream.send(json.dumps(
            {"toolResponse": {"functionResponses": responses}}))
