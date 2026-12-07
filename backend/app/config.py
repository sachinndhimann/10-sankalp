"""Settings, read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    google_client_id: str = field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_ID", ""))
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", "dev-only-change-me"))
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'sankalp.db'}"))
    allow_dev_login: bool = field(default_factory=lambda: _bool("ALLOW_DEV_LOGIN"))
    cookie_secure: bool = field(default_factory=lambda: _bool("COOKIE_SECURE"))
    session_days: int = field(default_factory=lambda: int(os.getenv("SESSION_DAYS", "30")))
    frontend_dir: Path = field(default_factory=lambda: Path(os.getenv("FRONTEND_DIR", str(BASE_DIR.parent / "frontend"))))


settings = Settings()
