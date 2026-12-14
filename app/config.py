"""
Application settings.

Values come from environment variables when they are set, otherwise sensible
defaults are used. Local data (the database and the secret key) lives in the
instance/ folder, which is not committed to Git.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INSTANCE_DIR = PROJECT_ROOT / "instance"


def _load_or_create_secret_key(instance_dir: Path) -> str:
    """The secret key signs login cookies. Create a random one on first run and
    keep it in instance/secret_key so users stay logged in after a restart."""
    key_file = instance_dir / "secret_key"
    if key_file.exists():
        return key_file.read_text(encoding="utf-8").strip()
    instance_dir.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    key_file.write_text(key, encoding="utf-8")
    return key


@dataclass
class Settings:
    database_url: str
    secret_key: str
    app_name: str = "Subscription Detective"
    # The OAuth client JSON downloaded from Google Cloud (for "Sign in with Google"
    # in the email scan). None or a missing file simply hides that option.
    google_client_file: Path | None = None

    # Reminder emails. With an SMTP server they are really sent; without one they are
    # saved as .eml files in outbox_dir (open them with any mail app); with neither
    # (tests) they are only kept in memory.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    mail_from: str | None = None
    outbox_dir: Path | None = None
    # Address of the app, used for links inside emails
    base_url: str = "http://127.0.0.1:8000"
    # How often the server checks for reminders to send; 0 = never (tests, or when an
    # outside scheduler runs "python -m app.reminders" instead)
    reminder_interval_minutes: int = 0
    # Look up unknown service names on Wikidata to suggest a category (only the
    # name is sent). Off by default so tests never use the network.
    category_lookup: bool = False
    # Email scan "AI check": a small model in Ollama double-checks what the rules
    # found. None = off (tests). The default address is this computer, so emails
    # never leave it.
    ollama_url: str | None = None
    ollama_model: str = "qwen3:8b"


def _ollama_url(value: str | None) -> str | None:
    value = (value or "http://127.0.0.1:11434").strip().rstrip("/")
    if value.lower() in ("0", "off", "no", "false", "none"):
        return None
    if not value.startswith(("http://", "https://")):
        raise ValueError("SD_OLLAMA_URL must start with http:// or https://")
    return value


def load_settings() -> Settings:
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    return Settings(
        database_url=os.environ.get("SD_DATABASE_URL", f"sqlite:///{INSTANCE_DIR / 'app.db'}"),
        secret_key=os.environ.get("SD_SECRET_KEY") or _load_or_create_secret_key(INSTANCE_DIR),
        google_client_file=Path(os.environ.get("SD_GOOGLE_CLIENT_FILE") or INSTANCE_DIR / "google_client.json"),
        smtp_host=os.environ.get("SD_SMTP_HOST") or None,
        smtp_port=int(os.environ.get("SD_SMTP_PORT") or 587),
        smtp_user=os.environ.get("SD_SMTP_USER") or None,
        smtp_password=os.environ.get("SD_SMTP_PASSWORD") or None,
        mail_from=os.environ.get("SD_MAIL_FROM") or None,
        outbox_dir=INSTANCE_DIR / "outbox",
        base_url=(os.environ.get("SD_BASE_URL") or "http://127.0.0.1:8000").rstrip("/"),
        reminder_interval_minutes=int(os.environ.get("SD_REMINDER_INTERVAL_MINUTES") or 60),
        category_lookup=(os.environ.get("SD_CATEGORY_LOOKUP") or "on").strip().lower() not in ("0", "off", "no", "false"),
        ollama_url=_ollama_url(os.environ.get("SD_OLLAMA_URL")),
        ollama_model=(os.environ.get("SD_OLLAMA_MODEL") or "qwen3:8b").strip(),
    )
