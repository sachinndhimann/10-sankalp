"""Settings, read from environment variables (see .env.example)."""
import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool = False) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


ON_VERCEL = bool(os.getenv("VERCEL"))


def _database_url() -> str:
    url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or ""
    if not url:
        # Vercel's filesystem is read-only apart from /tmp, which is wiped often: fine for a demo, not for real data.
        return "sqlite:////tmp/sankalp.db" if ON_VERCEL else f"sqlite:///{BASE_DIR / 'sankalp.db'}"
    # Hosted Postgres (Neon, Vercel Marketplace, Supabase) hands out postgres:// URLs; SQLAlchemy needs the driver named.
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


@dataclass(frozen=True)
class Settings:
    google_client_id: str = field(default_factory=lambda: os.getenv("GOOGLE_CLIENT_ID", ""))
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", "dev-only-change-me"))
    database_url: str = field(default_factory=_database_url)
    allow_dev_login: bool = field(default_factory=lambda: _bool("ALLOW_DEV_LOGIN"))
    cookie_secure: bool = field(default_factory=lambda: _bool("COOKIE_SECURE", ON_VERCEL))
    session_days: int = field(default_factory=lambda: int(os.getenv("SESSION_DAYS", "30")))
    anthropic_api_key: str = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "claude-haiku-5-5"))
    llm_daily_limit: int = field(default_factory=lambda: int(os.getenv("LLM_DAILY_LIMIT", "60")))
    public_url: str = field(default_factory=lambda: os.getenv("PUBLIC_URL", "").rstrip("/"))
    vapid_private_key: str = field(default_factory=lambda: os.getenv("VAPID_PRIVATE_KEY", ""))
    vapid_subject: str = field(default_factory=lambda: os.getenv("VAPID_SUBJECT", ""))
    cron_secret: str = field(default_factory=lambda: os.getenv("CRON_SECRET", ""))
    resend_api_key: str = field(default_factory=lambda: os.getenv("RESEND_API_KEY", ""))
    email_from: str = field(default_factory=lambda: os.getenv("EMAIL_FROM", ""))
    razorpay_key_id: str = field(default_factory=lambda: os.getenv("RAZORPAY_KEY_ID", ""))
    razorpay_key_secret: str = field(default_factory=lambda: os.getenv("RAZORPAY_KEY_SECRET", ""))
    razorpay_webhook_secret: str = field(default_factory=lambda: os.getenv("RAZORPAY_WEBHOOK_SECRET", ""))
    razorpay_plan_monthly: str = field(default_factory=lambda: os.getenv("RAZORPAY_PLAN_MONTHLY", ""))
    razorpay_plan_yearly: str = field(default_factory=lambda: os.getenv("RAZORPAY_PLAN_YEARLY", ""))
    price_monthly: int = field(default_factory=lambda: int(os.getenv("PRICE_MONTHLY", "149")))
    price_yearly: int = field(default_factory=lambda: int(os.getenv("PRICE_YEARLY", "999")))
    price_lifetime: int = field(default_factory=lambda: int(os.getenv("PRICE_LIFETIME", "2999")))
    free_ai_daily: int = field(default_factory=lambda: int(os.getenv("FREE_AI_DAILY", "3")))
    pro_emails: str = field(default_factory=lambda: os.getenv("PRO_EMAILS", ""))
    frontend_dir: Path = field(default_factory=lambda: Path(os.getenv("FRONTEND_DIR", str(BASE_DIR.parent / "frontend"))))


    @property
    def billing_on(self) -> bool:
        """Plans are only enforced once Razorpay is fully configured; until then everyone has everything."""
        return bool(self.razorpay_key_id and self.razorpay_key_secret and self.razorpay_webhook_secret)


settings = Settings()
