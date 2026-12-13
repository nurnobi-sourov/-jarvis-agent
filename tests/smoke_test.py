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
from app import config, tools, voice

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
r = c.get("/"); check("index serves", r.status_code == 200 and "Talk to Jarvis" in r.text)
print("\n%d failures" % len(fails))
sys.exit(1 if fails else 0)
