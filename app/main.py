"""Jarvis dashboard server: FastAPI + SQLite + one static page.

Run:  uvicorn app.main:app --host 0.0.0.0 --port 8000
"""
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from . import agent, config, db, news, tools, voice

app = FastAPI(title="Personal Jarvis", docs_url=None, redoc_url=None)
STATIC = Path(__file__).parent / "static"
COOKIE = "jarvis_session"
SESSION_DAYS = 7


# Idempotent; also makes the app work under test clients without lifespan.
db.init_db()
tools.notes_dir()  # second-brain folder


# ---- auth -----------------------------------------------------------------
def _make_token() -> str:
    expiry = str(int(time.time()) + SESSION_DAYS * 86400)
    sig = hmac.new(config.session_secret().encode(), expiry.encode(), hashlib.sha256).hexdigest()
    return f"{expiry}.{sig}"


def _valid_token(token: str | None) -> bool:
    if not token or not config.password():
        return False
    try:
        expiry, sig = token.split(".", 1)
        if int(expiry) < time.time():
            return False
    except ValueError:
        return False
    expected = hmac.new(config.session_secret().encode(), expiry.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


def require_auth(request: Request) -> None:
    if not config.password():
        raise HTTPException(503, "JARVIS_PASSWORD is not set on the server. Set it and restart.")
    if not _valid_token(request.cookies.get(COOKIE)):
        raise HTTPException(401, "Please log in.")


class LoginBody(BaseModel):
    password: str


@app.post("/api/login")
def login(body: LoginBody, response: Response):
    if not config.password():
        raise HTTPException(503, "JARVIS_PASSWORD is not set on the server. Set it and restart.")
    if not secrets.compare_digest(body.password, config.password()):
        raise HTTPException(401, "Wrong password.")
    response.set_cookie(
        COOKIE, _make_token(), max_age=SESSION_DAYS * 86400,
        httponly=True, samesite="lax", secure=config.cookie_secure(), path="/",
    )
    return {"ok": True}


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.get("/api/health")
def health():
    settings = db.get_settings()
    return {
        "ok": True,
        "password_configured": bool(config.password()),
        "gemini_key_configured": bool(config.gemini_api_key()),
        "llm_key_configured": bool(config.llm_api_key(settings["provider"])),
    }


@app.get("/api/me")
def me(request: Request):
    require_auth(request)
    settings = db.get_settings()
    return {"ok": True,
            "gemini_key_configured": bool(config.gemini_api_key()),
            "llm_key_configured": bool(config.llm_api_key(settings["provider"]))}


# ---- to-dos ---------------------------------------------------------------
class TodoBody(BaseModel):
    title: str = Field(min_length=1, max_length=300)


class TodoPatch(BaseModel):
    done: bool | None = None
    title: str | None = Field(default=None, max_length=300)


@app.get("/api/todos")
def get_todos(request: Request):
    require_auth(request)
    return {"todos": db.list_todos()}


@app.post("/api/todos", status_code=201)
def create_todo(body: TodoBody, request: Request):
    require_auth(request)
    return db.add_todo(body.title)


@app.patch("/api/todos/{todo_id}")
def patch_todo(todo_id: int, body: TodoPatch, request: Request):
    require_auth(request)
    todo = db.update_todo(todo_id, done=body.done, title=body.title)
    if todo is None:
        raise HTTPException(404, "To-do not found.")
    return todo


@app.delete("/api/todos/{todo_id}")
def remove_todo(todo_id: int, request: Request):
    require_auth(request)
    if not db.delete_todo(todo_id):
        raise HTTPException(404, "To-do not found.")
    return {"ok": True}


# ---- news -----------------------------------------------------------------
@app.get("/api/news")
async def get_news(request: Request, category: str = "all"):
    require_auth(request)
    if category not in ("bangladesh", "world", "all"):
        raise HTTPException(400, "category must be bangladesh, world, or all")
    return await news.fetch_news(category)


# ---- settings -------------------------------------------------------------
class SettingsBody(BaseModel):
    provider: str
    base_url: str = Field(max_length=300)
    model: str = Field(max_length=200)
    live_model: str = Field(default="gemini-4-live", max_length=120)
    voice_name: str = Field(default="Kore", max_length=60)
    language: str = Field(default="auto", max_length=10)


@app.get("/api/settings")
def get_settings(request: Request):
    require_auth(request)
    settings = db.get_settings()
    return {
        "settings": settings,
        "presets": config.PRESETS,
        "voices": config.VOICES,
        "languages": config.LANGUAGES,
        # booleans only, never the keys themselves
        "gemini_key_configured": bool(config.gemini_api_key()),
        "llm_key_configured": bool(config.llm_api_key(settings["provider"])),
    }


@app.post("/api/settings")
def save_settings(body: SettingsBody, request: Request):
    require_auth(request)
    if body.provider not in config.PRESETS:
        raise HTTPException(400, "Unknown provider.")
    if body.language not in config.LANGUAGES:
        raise HTTPException(400, "Language must be auto, bn, or en.")
    if body.base_url and not body.base_url.startswith(("http://", "https://")):
        raise HTTPException(400, "Base URL must start with http:// or https://")
    return {"settings": db.save_settings(body.model_dump())}


# ---- chat / agent ---------------------------------------------------------
class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
    # Long-term memory lives in the browser (localStorage) because free
    # hosting has no persistent disk; it rides along with each request and
    # is sanitized/capped server-side before entering the prompt.
    memories: list = Field(default_factory=list, max_length=200)


@app.get("/api/messages")
def get_messages(request: Request):
    require_auth(request)
    return {"messages": db.list_messages()}


@app.post("/api/chat")
async def chat(body: ChatBody, request: Request):
    require_auth(request)
    db.add_message("user", body.message.strip())
    result = await agent.run_agent(body.message.strip(), body.memories)
    saved = db.add_message("assistant", result["reply"], status=result["status"])
    return {"reply": result["reply"], "status": result["status"],
            "tools_used": result["tools_used"],
            "actions": result.get("actions", []),
            "message_id": saved["id"]}


@app.post("/api/messages/clear")
def clear_messages(request: Request):
    require_auth(request)
    db.clear_messages()
    return {"ok": True}


# ---- second-brain notes ---------------------------------------------------
@app.get("/api/notes")
def get_notes(request: Request, name: str = "memory"):
    require_auth(request)
    return {"name": name, "content": tools.read_notes(name),
            "notes": tools.list_notes()}


class NoteBody(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    name: str = Field(default="memory", max_length=60)


@app.post("/api/notes", status_code=201)
def post_note(body: NoteBody, request: Request):
    require_auth(request)
    return {"ok": True, "result": tools.append_note(body.text, body.name)}


# ---- voice (Gemini Live proxy) --------------------------------------------
@app.websocket("/ws/voice")
async def voice_ws(websocket: WebSocket):
    if not config.password() or not _valid_token(websocket.cookies.get(COOKIE)):
        await websocket.close(code=1008)
        return
    await voice.handle_voice(websocket)


# ---- frontend -------------------------------------------------------------
@app.get("/")
def index():
    # Always serve the newest dashboard (no stale cached page).
    return FileResponse(
        STATIC / "index.html",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@app.get("/static/avatar.jpg")
def avatar_image():
    return FileResponse(STATIC / "avatar.jpg", media_type="image/jpeg")


@app.exception_handler(404)
def not_found(request: Request, exc: HTTPException):
    return JSONResponse({"detail": "Not found."}, status_code=404)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
