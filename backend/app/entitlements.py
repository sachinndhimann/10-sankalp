"""Free and Pro: who gets what.

While Razorpay is not configured (`settings.billing_on` is false) nothing is gated: everyone has everything, so the app behaves
exactly as before. Once it is configured, the features below need Pro. People listed in PRO_EMAILS always have Pro.
"""
from datetime import datetime, timezone

from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth
from .config import settings
from .db import get_db
from .models import AiUsage, PlanRecord, User

FEATURES = {
    "ai_voice": "AI voice logging (free: a few a day)",
    "ai_reflection": "AI reflections",
    "year_card": "Year-in-review share card",
    "push_reminders": "Push reminders",
    "export": "Export to CSV",
    "ai_tools": "AI tools: Claude and MCP",
}


def comped(user: User) -> bool:
    return user.email.lower() in {e.strip().lower() for e in settings.pro_emails.split(",") if e.strip()}


def record(db: Session, user_id: int) -> PlanRecord | None:
    return db.get(PlanRecord, user_id)


def has_pro(db: Session, user: User) -> bool:
    if not settings.billing_on or comped(user):
        return True
    r = record(db, user.id)
    if r is None:
        return False
    if r.plan == "lifetime":
        return True
    return bool(r.plan in ("monthly", "yearly") and r.period_end and auth.as_utc(r.period_end) > datetime.now(timezone.utc))


def require_pro(feature: str, cookie_only: bool = False):
    """A dependency: the signed-in person, or HTTP 402 asking them to upgrade."""
    who = auth.cookie_user if cookie_only else auth.current_user

    def dep(user: User = Depends(who), db: Session = Depends(get_db)) -> User:
        if not has_pro(db, user):
            raise HTTPException(402, {"code": "pro_required", "feature": feature, "message": "This needs Ten Sankalps Pro"})
        return user
    return dep


def ai_limit(db: Session, user: User) -> int:
    return settings.llm_daily_limit if has_pro(db, user) else settings.free_ai_daily


def ai_used(db: Session, user_id: int, date: str) -> int:
    row = db.scalar(select(AiUsage).where(AiUsage.user_id == user_id, AiUsage.date == date))
    return row.count if row else 0


def ai_take(db: Session, user: User, date: str) -> bool:
    """Count one AI call against today's allowance. False when the allowance is used up (the caller then falls back to the basic rules)."""
    row = db.scalar(select(AiUsage).where(AiUsage.user_id == user.id, AiUsage.date == date))
    if row is None:
        row = AiUsage(user_id=user.id, date=date, count=0)
        db.add(row)
    if row.count >= ai_limit(db, user):
        return False
    row.count += 1
    db.commit()
    return True
