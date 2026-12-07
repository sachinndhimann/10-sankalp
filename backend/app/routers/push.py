"""Web Push reminders: subscriptions, a test push, and the scheduled job that sends the evening reminder."""
import secrets
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, entitlements, mailer, services, webpush
from ..config import settings
from ..db import get_db
from ..models import Checkin, PushSubscription, ReminderLog, User, UserPref

router = APIRouter(prefix="/api", tags=["push"])

TITLE = "Ten Sankalps · दस संकल्प"
BODY = "Nothing logged yet today. आज अभी कुछ नहीं लिखा।"


class SubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=1000, pattern=r"^https://")
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=10, max_length=100)


class Unsubscribe(BaseModel):
    endpoint: str = Field(max_length=1000)


@router.get("/push/config")
def push_config(user: User = Depends(auth.cookie_user)):
    return {"enabled": webpush.configured(), "public_key": webpush.public_key() if webpush.configured() else "", "email_fallback": mailer.configured()}


@router.post("/push/subscribe", status_code=201)
def subscribe(body: SubscriptionIn, user: User = Depends(entitlements.require_pro("push_reminders", cookie_only=True)), db: Session = Depends(get_db)):
    if not webpush.configured():
        raise HTTPException(503, "Push is not set up on this server (VAPID keys)")
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint))
    if sub is None:
        if len(db.scalars(select(PushSubscription.id).where(PushSubscription.user_id == user.id)).all()) >= 10:
            raise HTTPException(400, "Too many devices. Remove one first.")
        sub = PushSubscription(user_id=user.id, endpoint=body.endpoint, p256dh=body.p256dh, auth=body.auth)
        db.add(sub)
    else:  # the same browser signing in as someone else, or keys rotated
        sub.user_id, sub.p256dh, sub.auth = user.id, body.p256dh, body.auth
    db.commit()
    return {"ok": True}


@router.post("/push/unsubscribe")
def unsubscribe(body: Unsubscribe, user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    sub = db.scalar(select(PushSubscription).where(PushSubscription.endpoint == body.endpoint, PushSubscription.user_id == user.id))
    if sub:
        db.delete(sub)
        db.commit()
    return {"ok": True}


def push_to_user(db: Session, user_id: int, payload: dict) -> int:
    """Send to every device of a person; drop dead subscriptions. Returns how many devices accepted it."""
    sent = 0
    for sub in db.scalars(select(PushSubscription).where(PushSubscription.user_id == user_id)).all():
        r = webpush.send(sub.endpoint, sub.p256dh, sub.auth, payload)
        if r == "ok":
            sent += 1
        elif r == "gone":
            db.delete(sub)
    db.commit()
    return sent


@router.post("/push/test")
def push_test(user: User = Depends(entitlements.require_pro("push_reminders", cookie_only=True)), db: Session = Depends(get_db)):
    if not webpush.configured():
        raise HTTPException(503, "Push is not set up on this server (VAPID keys)")
    n = push_to_user(db, user.id, {"title": TITLE, "body": "This is a test reminder.", "url": "./"})
    if not n:
        raise HTTPException(404, "No working device is subscribed. Turn reminders on again from this device.")
    return {"sent": n}


# ---- the scheduled job ---------------------------------------------------------------------------------------------

WINDOW_MINUTES = 180  # a reminder is only sent within three hours after its time, so a late job never nags at midnight


def run_reminders(db: Session, now_utc: datetime | None = None) -> dict:
    now_utc = now_utc or datetime.now(ZoneInfo("UTC"))
    out = {"checked": 0, "push": 0, "email": 0, "skipped": 0}
    for pref in db.scalars(select(UserPref).where(UserPref.reminder_enabled.is_(True))).all():
        out["checked"] += 1
        try:
            local = now_utc.astimezone(ZoneInfo(pref.tz or "UTC"))
        except Exception:
            local = now_utc
        hh, mm = map(int, pref.reminder_time.split(":"))
        minutes_after = (local.hour * 60 + local.minute) - (hh * 60 + mm)
        today = local.date().isoformat()
        if not 0 <= minutes_after < WINDOW_MINUTES or db.scalar(select(ReminderLog.id).where(ReminderLog.user_id == pref.user_id, ReminderLog.date == today)):
            out["skipped"] += 1
            continue
        if db.scalar(select(Checkin.id).where(Checkin.user_id == pref.user_id, Checkin.date == today, Checkin.done.is_(True)).limit(1)):
            out["skipped"] += 1
            continue
        user = db.get(User, pref.user_id)
        if user is None or not entitlements.has_pro(db, user):
            out["skipped"] += 1  # reminders by push or email are a Pro feature
            continue
        channel = None
        if webpush.configured() and push_to_user(db, pref.user_id, {"title": TITLE, "body": BODY, "url": "./"}):
            channel = "push"
        elif user and mailer.send(user.email, "Ten Sankalps: nothing logged yet today", BODY + "\n\nOpen the app to log your day."):
            channel = "email"
        if channel:
            db.add(ReminderLog(user_id=pref.user_id, date=today, channel=channel))
            db.commit()
            out[channel] += 1
        else:
            out["skipped"] += 1
    return out


def _cron_ok(authorization: str | None) -> None:
    if not settings.cron_secret:
        raise HTTPException(503, "CRON_SECRET is not set on the server")
    given = (authorization or "")[7:] if (authorization or "").lower().startswith("bearer ") else ""
    if not secrets.compare_digest(given.encode(), settings.cron_secret.encode()):
        raise HTTPException(401, "Bad cron secret")


@router.api_route("/cron/reminders", methods=["GET", "POST"], include_in_schema=False)
def cron_reminders(authorization: str | None = Header(default=None), db: Session = Depends(get_db)):
    """Run every 10 to 15 minutes by a scheduler (GitHub Actions or Vercel Cron) with `Authorization: Bearer $CRON_SECRET`."""
    _cron_ok(authorization)
    return run_reminders(db)
