"""Razorpay over plain REST (https://razorpay.com/docs/api/): subscriptions for Pro monthly/yearly, orders for the lifetime unlock."""
import hashlib
import hmac

import requests
from fastapi import HTTPException

from .config import settings

API = "https://api.razorpay.com/v1"


def _req(method: str, path: str, json: dict | None = None) -> dict:
    """One call to Razorpay. Split out so tests can replace it."""
    if not settings.billing_on:
        raise HTTPException(503, "Payments are not set up on this server")
    try:
        r = requests.request(method, API + path, json=json, auth=(settings.razorpay_key_id, settings.razorpay_key_secret), timeout=20)
    except requests.RequestException as exc:
        raise HTTPException(502, "Could not reach Razorpay") from exc
    if r.status_code >= 400:
        try:
            msg = r.json().get("error", {}).get("description", "")
        except ValueError:
            msg = ""
        raise HTTPException(502, f"Razorpay refused the request{': ' + msg if msg else ''}")
    return r.json()


def plan_ids() -> dict[str, str]:
    return {"monthly": settings.razorpay_plan_monthly, "yearly": settings.razorpay_plan_yearly}


def plan_for_id(razorpay_plan_id: str) -> str | None:
    return next((k for k, v in plan_ids().items() if v and v == razorpay_plan_id), None)


def create_subscription(plan: str, user_id: int) -> dict:
    pid = plan_ids().get(plan)
    if not pid:
        raise HTTPException(503, f"The {plan} plan is not set up (RAZORPAY_PLAN_{plan.upper()})")
    return _req("POST", "/subscriptions", {"plan_id": pid, "total_count": 120 if plan == "monthly" else 10, "customer_notify": 1, "notes": {"user_id": str(user_id), "plan": plan}})


def create_order(user_id: int) -> dict:
    amount = settings.price_lifetime * 100
    return _req("POST", "/orders", {"amount": amount, "currency": "INR", "receipt": f"lifetime-{user_id}", "notes": {"user_id": str(user_id), "plan": "lifetime"}})


def fetch_subscription(sub_id: str) -> dict:
    return _req("GET", f"/subscriptions/{sub_id}")


def cancel_subscription(sub_id: str) -> dict:
    return _req("POST", f"/subscriptions/{sub_id}/cancel", {"cancel_at_cycle_end": 1})


def _hmac(secret: str, message: bytes) -> str:
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def verify_checkout(*, signature: str, payment_id: str, order_id: str = "", subscription_id: str = "") -> bool:
    """The signature Checkout hands the browser after a payment: HMAC-SHA256 with the key secret over `order|payment` or `payment|subscription`."""
    msg = f"{order_id}|{payment_id}" if order_id else f"{payment_id}|{subscription_id}"
    return bool(signature) and hmac.compare_digest(_hmac(settings.razorpay_key_secret, msg.encode()), signature)


def verify_webhook(body: bytes, signature: str) -> bool:
    return bool(signature and settings.razorpay_webhook_secret) and hmac.compare_digest(_hmac(settings.razorpay_webhook_secret, body), signature)
