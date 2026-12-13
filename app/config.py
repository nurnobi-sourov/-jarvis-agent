"""Configuration from environment variables only. Secrets never live in code
and are never sent to the frontend."""
import hashlib
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    d = Path(os.environ.get("DATA_DIR", str(BASE_DIR / "data")))
    d.mkdir(parents=True, exist_ok=True)
    return d


def password() -> str:
    return os.environ.get("JARVIS_PASSWORD", "")


def session_secret() -> str:
    s = os.environ.get("JARVIS_SESSION_SECRET", "")
    if s:
        return s
    return hashlib.sha256(("jarvis-session:" + password()).encode()).hexdigest()


def gemini_api_key() -> str:
    """Key for Gemini Live voice (and Gemini text if no LLM key is set)."""
    return os.environ.get("GEMINI_API_KEY", "")


def llm_api_key(provider: str = "") -> str:
    key = os.environ.get("LLM_API_KEY", "")
    if key:
        return key
    if provider == "gemini":
        return gemini_api_key()
    return ""


def cookie_secure() -> bool:
    return os.environ.get("COOKIE_SECURE", "false").strip().lower() in ("1", "true", "yes")


def timezone_name() -> str:
    return os.environ.get("JARVIS_TIMEZONE", "Asia/Dhaka")


# Text-brain presets: all speak the OpenAI-compatible /chat/completions API.
# Free-first. Model names checked December 2026; free catalogs change, so
# every field stays editable in Settings.
PRESETS = {
    "gemini": {
        "label": "Google Gemini — Free tier (recommended)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-3.8-flash",
    },
    "openrouter": {
        "label": "OpenRouter — Free models router",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "openrouter/free",
    },
    "openai": {
        "label": "OpenAI (ChatGPT API, paid)",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
    "custom": {
        "label": "Custom OpenAI-compatible API",
        "base_url": "",
        "model": "",
    },
}

# A few known Gemini prebuilt voices; free-text in Settings (catalog grows).
VOICES = ["Kore", "Aoede", "Puck", "Charon", "Fenrir", "Leda", "Orus", "Zephyr"]

LANGUAGES = {
    "auto": {"label": "Auto — match my language", "code": ""},
    "bn": {"label": "বাংলা (Bengali)", "code": "bn-BD"},
    "en": {"label": "English", "code": "en-US"},
}


def language_instruction(language: str) -> str:
    if language == "bn":
        return (
            "LANGUAGE: Speak and write in Bengali (বাংলা) by default. "
            "If the user asks to switch to English (e.g. 'English এ কথা বলো' "
            "or 'speak English'), switch to English immediately and stay in "
            "English until they ask for Bengali again."
        )
    if language == "en":
        return (
            "LANGUAGE: Speak and write in English by default. "
            "If the user asks to switch to Bengali (e.g. 'বাংলায় বলো' or "
            "'speak Bengali'), switch to Bengali immediately and stay in "
            "Bengali until they ask for English again."
        )
    return (
        "LANGUAGE: Match the user's language. If they speak or write Bengali "
        "or Banglish (Bengali in Latin letters), reply in Bengali — natural, "
        "friendly Dhaka-style Bengali, mixing in English words the way they do. "
        "If they use English, reply in English. If they ask to switch language "
        "('English এ কথা বলো', 'বাংলায় বলো', 'speak English'), switch "
        "immediately and stay in that language until they switch again or "
        "clearly change language themselves."
    )


def default_settings() -> dict:
    provider = os.environ.get("LLM_PROVIDER", "gemini").strip().lower()
    if provider not in PRESETS:
        provider = "custom"
    preset = PRESETS[provider]
    language = os.environ.get("JARVIS_LANGUAGE", "auto").strip().lower()
    if language not in LANGUAGES:
        language = "auto"
    return {
        "provider": provider,
        "base_url": os.environ.get("LLM_BASE_URL", preset["base_url"]),
        "model": os.environ.get("LLM_MODEL", preset["model"]),
        "live_model": os.environ.get("GEMINI_LIVE_MODEL", "gemini-4-live"),
        "voice_name": os.environ.get("JARVIS_VOICE", "Kore"),
        "language": language,
    }
