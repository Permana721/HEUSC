"""Application configuration and secret loading from environment variables / .env."""

import os
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

os.environ["TZ"] = "Asia/Jakarta"
if hasattr(time, "tzset"):
    time.tzset()

JAKARTA_TZ = ZoneInfo("Asia/Jakarta")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_FILE_PATH = os.path.join(BASE_DIR, ".env")

# Load .env if present; existing OS / systemd EnvironmentFile variables take precedence.
load_dotenv(ENV_FILE_PATH, override=False)


def _require_env(name: str) -> str:
    val = os.getenv(name, "").strip()
    if not val:
        raise RuntimeError(f"Missing required environment variable: {name}. Please set it in {ENV_FILE_PATH}.")
    return val


def _require_int_env(name: str) -> int:
    raw = _require_env(name)
    try:
        return int(raw)
    except ValueError as exc:
        raise RuntimeError(f"Environment variable {name} must be an integer, got: {raw!r}") from exc


def now_wib() -> datetime:
    return datetime.now(JAKARTA_TZ).replace(tzinfo=None)


def now_wib_str() -> str:
    return datetime.now(JAKARTA_TZ).strftime("%Y-%m-%d %H:%M")


# Secrets & IDs
DISCORD_TOKEN: str = _require_env("DISCORD_TOKEN")
CHANNEL_ID: int | None = int(os.getenv("CHANNEL_ID")) if os.getenv("CHANNEL_ID", "").strip().isdigit() else None
OWNER_DISCORD_ID: int = _require_int_env("OWNER_DISCORD_ID")
GROQ_API_KEY: str = _require_env("GROQ_API_KEY")
UNIBI_NPM: str = os.getenv("UNIBI_NPM", "").strip()
UNIBI_PASSWORD: str = os.getenv("UNIBI_PASSWORD", "").strip()

# File & Directory Paths
SCRIPT_DIR: str = os.path.join(BASE_DIR, "script")
SCRIPT_LOG_DIR: str = os.path.join(SCRIPT_DIR, ".logs")
BOT_LOG_FILE: str = os.getenv("BOT_LOG_FILE", "/home/permana/services/logs/bot.log")
LOCK_FILE_PATH: str = os.path.join(BASE_DIR, "bot.lock")
SETTINGS_FILE_PATH: str = os.path.join(BASE_DIR, "bot_settings.json")
ALARMS_FILE_PATH: str = os.path.join(BASE_DIR, "alarms.json")
TASK_LIST_FILE_PATH: str = os.path.join(BASE_DIR, "task_list.json")
CRON_JOBS_FILE_PATH: str = os.path.join(BASE_DIR, "cron_jobs.json")
SCRAPER_LOG_FILE: str = os.path.join(BASE_DIR, "scraper_debug.log")
FAILED_HTML_DUMP: str = os.path.join(BASE_DIR, "last_failed_page.html")

# Groq AI Settings
GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
ACTIVE_GROQ_MODELS: list[str] = [
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]
ACTIVE_GROQ_VISION_MODELS: list[str] = [
    "qwen/qwen3.8-27b",
]
AI_TIMEOUT_SECONDS: float = 180.0