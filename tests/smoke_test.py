"""Smoke tests: run with  python3 tests/smoke_test.py
Uses a temp DATA_DIR and no real API keys."""
import os, sys, tempfile
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="jarvis-test-")
os.environ["JARVIS_PASSWORD"] = "test-password-123"
for k in ("GEMINI_API_KEY", "LLM_API_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi.testclient import TestClient
from app.main import app
from app import agent, config, tools, voice

c = TestClient(app)
fails = []
def check(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name, extra)
    if not cond: fails.append(name)

r = c.get("/api/health"); check("health", r.status_code == 200 and r.json()["ok"], r.text[:120])
check("health no keys", r.json()["gemini_key_configured"] is False)
r = c.get("/api/todos"); check("auth required", r.status_code == 401)
r = c.post("/api/login", json={"password": "wrong"}); check("wrong password", r.status_code == 401)
r = c.post("/api/login", json={"password": "test-password-123"}); check("login", r.status_code == 200)
r = c.post("/api/todos", json={"title": "Buy rice"}); tid = r.json()["id"]
check("todo create", r.status_code == 201)
r = c.patch(f"/api/todos/{tid}", json={"done": True}); check("todo complete", r.json()["done"] is True)
r = c.get("/api/todos"); check("todo list", len(r.json()["todos"]) == 1)
r = c.delete(f"/api/todos/{tid}"); check("todo delete", r.json()["ok"])
r = c.post("/api/chat", json={"message": "hello"})
check("chat no key -> setup msg", r.json()["status"] == "setup_needed", r.text[:100])
r = c.get("/api/settings")
check("settings defaults", r.json()["settings"]["language"] == "auto"
      and r.json()["settings"]["live_model"] == "gemini-4-live")
r = c.post("/api/settings", json={"provider": "openrouter",
    "base_url": "https://openrouter.ai/api/v1", "model": "openrouter/free",
    "live_model": "gemini-4-live", "voice_name": "Aoede", "language": "bn"})
check("settings save bn", r.json()["settings"]["language"] == "bn")
r = c.post("/api/settings", json={"provider": "gemini", "base_url": "x",
    "model": "m", "language": "xx"})
check("settings bad language rejected", r.status_code == 400)
r = c.post("/api/notes", json={"text": "Owner likes soft female voice"})
check("note save", r.status_code == 201)
r = c.get("/api/notes"); check("note read", "soft female voice" in r.json()["content"])
r = c.get("/api/news?category=bangladesh")
check("news graceful", r.status_code == 200 and "items" in r.json(),
      f"items={len(r.json().get('items', []))} errors={r.json().get('errors')}")
# voice websocket without key -> clean error, no crash
with c.websocket_connect("/ws/voice") as ws:
    msg = ws.receive_json()
    check("voice no-key clean error", msg.get("code") == "no_gemini_key", str(msg)[:120])
# voice setup message shape (bn language code wired)
setup = voice._setup_message({"language": "bn", "voice_name": "Kore",
                              "live_model": "gemini-4-live"}, None)["setup"]
check("live setup model", setup["model"] == "models/gemini-4-live")
check("live setup bn-BD", setup["generationConfig"]["speechConfig"]["languageCode"] == "bn-BD")
check("live setup tools", bool(setup["tools"][0]["functionDeclarations"]))
check("no shell tool", all(t["function"]["name"] != "run_shell" for t in tools.tool_definitions()))
check("language instruction switch", "English এ কথা বলো" in config.language_instruction("auto"))
# ---- phase 2: screen share + open_url ----
import asyncio, base64
check("open_url tool listed",
      any(t["function"]["name"] == "open_url" for t in tools.tool_definitions()))
check("open_url in live setup",
      any(d["name"] == "open_url" for d in setup["tools"][0]["functionDeclarations"]))
ok, cleaned = tools.validate_open_url("https://www.youtube.com/")
check("open_url accepts https", ok and cleaned == "https://www.youtube.com/")
for bad in ("javascript:alert(1)", "data:text/html,hi", "file:///etc/passwd",
            "https://user:pass@example.com/", "not a url", ""):
    check(f"open_url rejects {bad[:24]!r}", not tools.validate_open_url(bad)[0])
out = asyncio.run(tools.execute("open_url", {"url": "https://www.youtube.com", "title": "YouTube"}))
check("open_url execute", "youtube.com" in out and "Opening" in out, out[:80])
out = asyncio.run(tools.execute("open_url", {"url": "javascript:alert(1)"}))
check("open_url execute blocked", out.startswith("Could not open"), out[:80])
r = c.post("/api/chat", json={"message": "YouTube open koro"})
check("chat response has actions", r.json().get("actions") == [], r.text[:120])
jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 64 + b"\xff\xd9").decode()
msg = voice._screen_frame_message(jpeg)
check("screen frame shape", msg == {"realtimeInput": {"video": {
    "data": jpeg, "mimeType": "image/jpeg"}}})
check("screen frame rejects png", voice._screen_frame_message(
    base64.b64encode(b"\x89PNG" + b"\x00" * 32).decode()) is None)
check("screen frame rejects bad b64", voice._screen_frame_message("!!!not-b64!!!") is None)
check("screen frame rejects empty/none",
      voice._screen_frame_message("") is None and voice._screen_frame_message(None) is None)
big = base64.b64encode(b"\xff\xd8" + b"\x00" * (voice.MAX_SCREEN_FRAME_BYTES + 1)).decode()
check("screen frame rejects oversized", voice._screen_frame_message(big) is None)
instr = setup["systemInstruction"]["parts"][0]["text"]
check("live instruction screen guidance", "Share screen" in instr and "স্ক্রিন দেখান" in instr)
check("live instruction open_url", "open_url" in instr)
r = c.get("/"); check("index serves", r.status_code == 200 and "Talk to Jarvis" in r.text)
check("index screen share UI", "Share screen / স্ক্রিন দেখান" in r.text
      and "getDisplayMedia" in r.text and "screen_frame" in r.text)
check("index open card UI", "showOpenCard" in r.text and "open_url" in r.text)

# ---- phase 3: avatar + long-term memory ----
check("remember tool listed",
      any(t["function"]["name"] == "remember" for t in tools.tool_definitions()))
check("remember in live setup",
      any(d["name"] == "remember" for d in setup["tools"][0]["functionDeclarations"]))
entry = tools.make_memory_entry("  Owner   prefers Bengali voice  ", "preference")
check("memory entry cleaned", entry["text"] == "Owner prefers Bengali voice"
      and entry["category"] == "preference" and entry["id"])
check("memory entry empty -> None", tools.make_memory_entry("   ") is None)
check("memory bad category -> other",
      tools.make_memory_entry("x", "bogus")["category"] == "other")
san = tools.sanitize_memories([
    {"text": "Lives in Dhaka", "category": "fact"},
    {"text": "lives in dhaka"},                      # duplicate, dropped
    "Building a Jarvis agent",                        # bare string ok
    {"text": ""}, 42, None, {"nope": 1},              # junk dropped
    {"text": "x" * 900},                              # capped
])
check("sanitize memories", len(san) == 3 and len(san[2]["text"]) == tools.MAX_MEMORY_CHARS,
      str([m["text"][:24] for m in san]))
check("sanitize non-list", tools.sanitize_memories("nope") == [])
check("sanitize caps count", len(tools.sanitize_memories(
    [{"text": f"fact {i}"} for i in range(150)])) == tools.MAX_MEMORIES)
ctx = tools.memory_context(san)
check("memory context injected", "Lives in Dhaka" in ctx and "Long-term memory" in ctx)
check("memory context empty", "nothing saved yet" in tools.memory_context([]))
out = asyncio.run(tools.execute("remember",
    {"text": "Owner is building Jarvis", "category": "project"}))
check("remember execute", out.startswith("Remembered [project]"), out[:80])
r = c.get("/api/notes")
check("remember mirrors to notes", "Owner is building Jarvis" in r.json()["content"])
setup_mem = voice._setup_message(
    {"language": "auto", "voice_name": "Kore", "live_model": "gemini-4-live"},
    None, memories=[{"text": "Owner likes soft female voice", "category": "preference"}]
)["setup"]
instr_mem = setup_mem["systemInstruction"]["parts"][0]["text"]
check("live instruction has memory", "soft female voice" in instr_mem
      and "remember tool" in instr_mem)
check("agent prompt has memory + proactive rule",
      "soft female voice" in agent.system_prompt(
          "auto", [{"text": "Owner likes soft female voice"}])
      and "proactively" in agent.system_prompt("auto", []))
r = c.post("/api/chat", json={"message": "hello",
    "memories": [{"text": "Lives in Dhaka", "category": "fact"}]})
check("chat accepts memories", r.status_code == 200 and "actions" in r.json(), r.text[:100])
r = c.get("/")
check("index avatar", 'id="orb"' in r.text and "avatar-float" in r.text
      and "Tap to talk" in r.text and "কথা বলুন" in r.text)
check("index avatar states", all(k in r.text for k in
      ("@keyframes blink", "mouth-open", "#orb.speaking", "#orb.listening",
       "#orb.thinking", "--look-x", "avatarLook")))
check("index memory panel", all(k in r.text for k in
      ("memoryCard", "jarvis_memories_v1", "localStorage", "memoryExport",
       "memoryImportBtn", "loadMemories", '"memories"')))

print("\n%d failures" % len(fails))
sys.exit(1 if fails else 0)
