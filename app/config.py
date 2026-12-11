"""Runtime settings, all from environment variables (nothing secret is committed)."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# --- storage -------------------------------------------------------------------
# On Hamravesh mount a persistent disk at /srv/storage, otherwise the SQLite file
# disappears on every redeploy.
DB_PATH = Path(os.getenv("VOICE_DB_PATH", BASE_DIR / "storage" / "voice.db"))
PROMPTS_DIR = BASE_DIR / "prompts"
DATA_DIR = BASE_DIR / "data"
STATIC_DIR = BASE_DIR / "static"

# --- Gemini --------------------------------------------------------------------
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
# Set GEMINI_BASE_URL to a relay/gateway if Google is unreachable from the server.
GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
GEMINI_TTS_MODEL = os.getenv("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
GEMINI_VOICE = os.getenv("GEMINI_VOICE", "Kore")
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "40"))

# Without a key the app falls back to a rule-based stand-in (clearly labelled
# "offline-rules" everywhere). Set to 0 to make a missing key a hard error instead.
ALLOW_OFFLINE_MODEL = _flag("ALLOW_OFFLINE_MODEL", True)

# --- prompt --------------------------------------------------------------------
# Defaults to the version named in prompts/VERSION.
PROMPT_VERSION = os.getenv("PROMPT_VERSION", "")

# --- daily job -----------------------------------------------------------------
TZ_NAME = os.getenv("TZ_NAME", "Asia/Tehran")
DAILY_CALL_TIME = os.getenv("DAILY_CALL_TIME", "10:00")  # HH:MM in TZ_NAME
SCHEDULER_ENABLED = _flag("SCHEDULER_ENABLED", True)
SCHEDULER_POLL_SECONDS = int(os.getenv("SCHEDULER_POLL_SECONDS", "30"))
SEED_DEMO_NUMBERS = _flag("SEED_DEMO_NUMBERS", True)
# Manual dashboard calls obey "no second call to an answered number the same day"
# unless this is switched on for testing.
ALLOW_REPEAT_CALLS = _flag("ALLOW_REPEAT_CALLS", False)

# --- call limits ---------------------------------------------------------------
MAX_CALLER_TURNS = int(os.getenv("MAX_CALLER_TURNS", "6"))
MAX_UTTERANCE_CHARS = 1000

# --- public endpoint protection -----------------------------------------------
# If set, every /api/ request must send it as X-Admin-Token (or Bearer). The
# dashboard lists phone numbers and transcripts, so set this on Hamravesh.
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "30"))
