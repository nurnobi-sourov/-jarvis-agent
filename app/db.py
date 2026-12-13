"""SQLite storage: to-dos, chat history, and non-secret settings."""
import sqlite3
import threading
from datetime import datetime, timezone

from . import config

_lock = threading.Lock()


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(config.data_dir() / "jarvis.db")
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _lock, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'done',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---- to-dos -------------------------------------------------------------
def list_todos() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT * FROM todos ORDER BY done, id DESC").fetchall()
    return [dict(r) | {"done": bool(r["done"])} for r in rows]


def add_todo(title: str) -> dict:
    title = title.strip()[:300]
    with _lock, _conn() as c:
        cur = c.execute(
            "INSERT INTO todos (title, created_at) VALUES (?, ?)", (title, _now())
        )
        row = c.execute("SELECT * FROM todos WHERE id=?", (cur.lastrowid,)).fetchone()
    return dict(row) | {"done": bool(row["done"])}


def update_todo(todo_id: int, done: bool | None = None, title: str | None = None) -> dict | None:
    with _lock, _conn() as c:
        row = c.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()
        if row is None:
            return None
        new_done = row["done"] if done is None else int(done)
        new_title = row["title"] if title is None else title.strip()[:300]
        c.execute("UPDATE todos SET done=?, title=? WHERE id=?", (new_done, new_title, todo_id))
        row = c.execute("SELECT * FROM todos WHERE id=?", (todo_id,)).fetchone()
    return dict(row) | {"done": bool(row["done"])}


def delete_todo(todo_id: int) -> bool:
    with _lock, _conn() as c:
        cur = c.execute("DELETE FROM todos WHERE id=?", (todo_id,))
    return cur.rowcount > 0


# ---- chat history -------------------------------------------------------
def add_message(role: str, content: str, status: str = "done") -> dict:
    with _lock, _conn() as c:
        cur = c.execute(
            "INSERT INTO messages (role, content, status, created_at) VALUES (?, ?, ?, ?)",
            (role, content, status, _now()),
        )
        row = c.execute("SELECT * FROM messages WHERE id=?", (cur.lastrowid,)).fetchone()
    return dict(row)


def list_messages(limit: int = 100) -> list[dict]:
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM (SELECT * FROM messages ORDER BY id DESC LIMIT ?) ORDER BY id",
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


def clear_messages() -> None:
    with _lock, _conn() as c:
        c.execute("DELETE FROM messages")


# ---- settings (never secrets) -------------------------------------------
def get_settings() -> dict:
    settings = config.default_settings()
    with _conn() as c:
        for row in c.execute("SELECT key, value FROM settings"):
            if row["key"] in settings:
                settings[row["key"]] = row["value"]
    return settings


def save_settings(values_in: dict) -> dict:
    allowed = set(config.default_settings())
    values = {
        k: str(v).strip() for k, v in values_in.items() if k in allowed
    }
    if "base_url" in values:
        values["base_url"] = values["base_url"].rstrip("/")
    with _lock, _conn() as c:
        c.executemany(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            list(values.items()),
        )
    return get_settings()
