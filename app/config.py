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


def load_settings() -> Settings:
    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    return Settings(
        database_url=os.environ.get("SD_DATABASE_URL", f"sqlite:///{INSTANCE_DIR / 'app.db'}"),
        secret_key=os.environ.get("SD_SECRET_KEY") or _load_or_create_secret_key(INSTANCE_DIR),
        google_client_file=Path(os.environ.get("SD_GOOGLE_CLIENT_FILE") or INSTANCE_DIR / "google_client.json"),
    )
