"""Plans and payments: Razorpay subscriptions (Pro monthly/yearly) and a one-time order (lifetime).

Flow: the app asks /checkout for a Razorpay subscription or order, opens Razorpay Checkout in the browser, and sends the signed
result to /verify so Pro starts at once. The webhook is the source of truth afterwards (renewals, failures, cancellations, refunds).
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import auth, entitlements, razorpay, services
from ..config import settings
from ..db import get_db
from ..models import BillingEvent, BillingRef, PlanRecord, User

router = APIRouter(prefix="/api/billing", tags=["billing"])
PLANS = ("monthly", "yearly", "lifetime")


def _plan_row(db: Session, user_id: int) -> PlanRecord:
    r = db.get(PlanRecord, user_id)
    if r is None:
        r = PlanRecord(user_id=user_id, plan="free")
        db.add(r)
        db.flush()
    return r


def _ts(v) -> datetime | None:
    return datetime.fromtimestamp(int(v), tz=timezone.utc) if v else None


def prices() -> dict:
    ids = razorpay.plan_ids()
    return {"monthly": {"amount": settings.price_monthly, "available": bool(ids["monthly"])},
            "yearly": {"amount": settings.price_yearly, "available": bool(ids["yearly"])},
            "lifetime": {"amount": settings.price_lifetime, "available": True}}


def status_of(db: Session, user: User) -> dict:
    r = entitlements.record(db, user.id)
    today = services.today_for(db, user)
    return {
        "billing": settings.billing_on, "pro": entitlements.has_pro(db, user), "comped": entitlements.comped(user),
        "plan": r.plan if r else "free", "status": r.status if r else "",
        "period_end": r.period_end.isoformat() if r and r.period_end else None, "cancel_at_period_end": bool(r and r.cancel_at_period_end),
        "prices": prices(), "key_id": settings.razorpay_key_id,
        "ai": {"limit": entitlements.ai_limit(db, user), "used": entitlements.ai_used(db, user.id, today)},
        "features": entitlements.FEATURES,
    }


@router.get("/status")
def status(user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    return status_of(db, user)


class Checkout(BaseModel):
    plan: str = Field(pattern="^(monthly|yearly|lifetime)$")


@router.post("/checkout")
def checkout(body: Checkout, user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    if not settings.billing_on:
        raise HTTPException(503, "Payments are not set up on this server")
    cur = entitlements.record(db, user.id)
    if cur and cur.plan == "lifetime":
        raise HTTPException(400, "You already have the lifetime plan")
    if entitlements.has_pro(db, user) and not entitlements.comped(user) and cur and cur.plan in ("monthly", "yearly") and not cur.cancel_at_period_end:
        raise HTTPException(400, "You already have a plan. Cancel it first to switch.")
    if body.plan == "lifetime":
        o = razorpay.create_order(user.id)
        db.add(BillingRef(ref_id=o["id"], user_id=user.id, kind="order", plan="lifetime", amount=o["amount"]))
        db.commit()
        return {"kind": "order", "key_id": settings.razorpay_key_id, "order_id": o["id"], "amount": o["amount"], "currency": "INR"}
    s = razorpay.create_subscription(body.plan, user.id)
    db.add(BillingRef(ref_id=s["id"], user_id=user.id, kind="subscription", plan=body.plan))
    db.commit()
    return {"kind": "subscription", "key_id": settings.razorpay_key_id, "subscription_id": s["id"]}


def apply_subscription(db: Session, user_id: int, entity: dict, plan_hint: str, verified_payment: bool = False) -> PlanRecord:
    """Copy a Razorpay subscription's state onto the person's plan. Access never moves backwards here; it only ends when the paid period does."""
    r = _plan_row(db, user_id)
    if r.plan == "lifetime":
        return r
    plan = razorpay.plan_for_id(entity.get("plan_id", "")) or plan_hint
    status = entity.get("status", "")
    end = _ts(entity.get("current_end"))
    if end is None and verified_payment:  # a payment the browser proved with its signature, before Razorpay's own record caught up
        end = datetime.now(timezone.utc) + timedelta(days=31 if plan == "monthly" else 366)
    if entity.get("id") and entity["id"] != r.subscription_id:
        r.cancel_at_period_end = False  # a new subscription replaces the old, cancelled one
    r.plan, r.status, r.subscription_id = plan, status, entity.get("id", r.subscription_id)
    if end and (r.period_end is None or auth.as_utc(r.period_end) < end):
        r.period_end = end
    if status in ("cancelled", "completed"):
        r.cancel_at_period_end = True
    return r


def grant_lifetime(db: Session, user_id: int, ref: BillingRef) -> None:
    r = _plan_row(db, user_id)
    r.plan, r.status, r.period_end, r.cancel_at_period_end = "lifetime", "paid", None, False
    ref.paid = True


class Verify(BaseModel):
    razorpay_payment_id: str = Field(max_length=64)
    razorpay_signature: str = Field(max_length=128)
    razorpay_order_id: str = Field(default="", max_length=64)
    razorpay_subscription_id: str = Field(default="", max_length=64)


@router.post("/verify")
def verify(body: Verify, user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    ref_id = body.razorpay_order_id or body.razorpay_subscription_id
    ref = db.get(BillingRef, ref_id) if ref_id else None
    if ref is None or ref.user_id != user.id:
        raise HTTPException(404, "Unknown payment")
    if not razorpay.verify_checkout(signature=body.razorpay_signature, payment_id=body.razorpay_payment_id, order_id=body.razorpay_order_id, subscription_id=body.razorpay_subscription_id):
        raise HTTPException(400, "The payment could not be verified")
    if ref.kind == "order":
        grant_lifetime(db, user.id, ref)
    else:
        try:
            entity = razorpay.fetch_subscription(ref.ref_id)
        except HTTPException:
            entity = {"id": ref.ref_id, "status": "active"}
        apply_subscription(db, user.id, entity, ref.plan, verified_payment=True)
    db.commit()
    return status_of(db, user)


@router.post("/cancel")
def cancel(user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    """Stop renewing. Pro stays until the end of the period already paid for."""
    r = entitlements.record(db, user.id)
    if r is None or r.plan not in ("monthly", "yearly") or not r.subscription_id:
        raise HTTPException(400, "There is no subscription to cancel")
    razorpay.cancel_subscription(r.subscription_id)
    r.cancel_at_period_end = True
    db.commit()
    return status_of(db, user)


# ---- webhook ------------------------------------------------------------------------------------------------------

def _entity(payload: dict, key: str) -> dict:
    return (payload.get(key) or {}).get("entity") or {}


def handle_event(db: Session, event: str, payload: dict) -> None:
    if event.startswith("subscription."):
        sub = _entity(payload, "subscription")
        ref = db.get(BillingRef, sub.get("id", ""))
        user_id = ref.user_id if ref else int((sub.get("notes") or {}).get("user_id") or 0)
        if not user_id or db.get(User, user_id) is None:
            return
        apply_subscription(db, user_id, sub, ref.plan if ref else (sub.get("notes") or {}).get("plan", "monthly"))
    elif event == "order.paid":
        order = _entity(payload, "order")
        ref = db.get(BillingRef, order.get("id", ""))
        if ref and ref.kind == "order" and int(order.get("amount_paid", 0)) >= ref.amount:
            grant_lifetime(db, ref.user_id, ref)
    elif event == "refund.processed":
        order_id = _entity(payload, "payment").get("order_id", "")
        ref = db.get(BillingRef, order_id) if order_id else None
        if ref and ref.kind == "order" and ref.paid and int(_entity(payload, "refund").get("amount", 0)) >= ref.amount:
            r = db.get(PlanRecord, ref.user_id)
            if r and r.plan == "lifetime":
                r.plan, r.status = "free", "refunded"
            ref.paid = False


@router.post("/webhook", include_in_schema=False)
async def webhook(request: Request, x_razorpay_signature: str = Header(default=""), x_razorpay_event_id: str = Header(default=""), db: Session = Depends(get_db)):
    body = await request.body()
    if not razorpay.verify_webhook(body, x_razorpay_signature):
        raise HTTPException(400, "Bad signature")
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise HTTPException(400, "Bad JSON") from exc
    eid = x_razorpay_event_id or hashlib.sha256(body).hexdigest()
    if db.get(BillingEvent, eid):
        return {"ok": True, "duplicate": True}
    try:
        handle_event(db, str(data.get("event", "")), data.get("payload") or {})
        db.add(BillingEvent(event_id=eid, type=str(data.get("event", ""))[:60]))
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(500, "Could not process the event")  # Razorpay will retry
    return {"ok": True}
