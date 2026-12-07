import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import razorpay
from app.config import settings
from app.main import app
from tests.conftest import login

SECRET, WH = "key_secret_test", "whsec_test"
D = "2026-03-10"


def sign(secret, msg: str) -> str:
    return hmac.new(secret.encode(), msg.encode(), hashlib.sha256).hexdigest()


def setf(**kw):
    for k, v in kw.items():
        object.__setattr__(settings, k, v)


@pytest.fixture
def billing(monkeypatch):
    old = {k: getattr(settings, k) for k in ("razorpay_key_id", "razorpay_key_secret", "razorpay_webhook_secret", "razorpay_plan_monthly", "razorpay_plan_yearly", "pro_emails", "free_ai_daily", "anthropic_api_key")}
    setf(razorpay_key_id="rzp_test_x", razorpay_key_secret=SECRET, razorpay_webhook_secret=WH, razorpay_plan_monthly="plan_m", razorpay_plan_yearly="plan_y", free_ai_daily=2)
    calls = []

    def fake(method, path, json=None):
        calls.append((method, path, json))
        if path == "/subscriptions" and method == "POST":
            return {"id": f"sub_{len(calls)}", "plan_id": json["plan_id"], "status": "created"}
        if path == "/orders":
            return {"id": f"order_{len(calls)}", "amount": json["amount"]}
        if method == "GET" and path.startswith("/subscriptions/"):
            return {"id": path.split("/")[-1], "plan_id": "plan_m", "status": "active", "current_end": int(time.time()) + 30 * 86400}
        if path.endswith("/cancel"):
            return {"status": "active"}
        raise AssertionError(path)
    monkeypatch.setattr(razorpay, "_req", fake)
    yield calls
    setf(**old)


def pro(c):
    return c.get("/api/billing/status").json()["pro"]


def webhook(c, event, payload, secret=WH, eid=None):
    body = json.dumps({"event": event, "payload": payload})
    return c.post("/api/billing/webhook", content=body, headers={"X-Razorpay-Signature": sign(secret, body), "X-Razorpay-Event-Id": eid or f"evt_{time.time_ns()}"})


def subscribe(c, plan="monthly"):
    r = c.post("/api/billing/checkout", json={"plan": plan}).json()
    sub = r["subscription_id"]
    return sub, c.post("/api/billing/verify", json={"razorpay_payment_id": "pay_1", "razorpay_subscription_id": sub, "razorpay_signature": sign(SECRET, f"pay_1|{sub}")})


# ---- billing off: nothing changes ----

def test_everything_is_open_while_billing_is_off(user_client):
    s = user_client.get("/api/billing/status").json()
    assert s["billing"] is False and s["pro"] is True
    assert user_client.get("/api/year/2026").status_code == 200
    assert user_client.post("/api/tokens", json={}).status_code == 201
    assert user_client.post("/api/billing/checkout", json={"plan": "monthly"}).status_code == 503


# ---- gates ----

def test_free_plan_is_gated(user_client, billing):
    assert pro(user_client) is False
    for r in (user_client.get("/api/year/2026"), user_client.post("/api/tokens", json={}), user_client.get("/api/export.csv"),
              user_client.post("/api/push/test")):
        assert r.status_code == 402 and r.json()["detail"]["code"] == "pro_required", r.text
    # free features still work, and the plain JSON backup is never locked
    assert user_client.put(f"/api/days/{D}/sankalps/s1", json={"done": True}).status_code == 200
    assert user_client.get("/api/backup").status_code == 200
    assert user_client.get("/api/reflection?period=month&end=2026-03-31").json()["engine"] == "basic"


def test_mcp_needs_pro(user_client, billing):
    setf(pro_emails="sachin@example.com")
    tok = user_client.post("/api/tokens", json={}).json()["token"]
    ok = lambda: TestClient(app).post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": f"Bearer {tok}"}).status_code
    assert ok() == 200
    setf(pro_emails="")
    assert ok() == 402


def test_comped_emails_are_always_pro(user_client, billing):
    setf(pro_emails="a@b.com, Sachin@Example.com")
    assert pro(user_client) is True and user_client.get("/api/year/2026").status_code == 200


def test_free_ai_allowance_then_basic_rules(user_client, billing, monkeypatch):
    from app import llm
    setf(anthropic_api_key="k")
    monkeypatch.setattr(llm, "complete", lambda *a, **k: '{"diary":"ai wrote this"}')
    engines = [user_client.post("/api/voice/parse", json={"text": "spent 50 on tea", "date": D}).json() for _ in range(3)]
    assert [e["engine"] for e in engines] == ["llm", "llm", "basic"] and engines[2]["notice"] == "ai_limit"
    assert user_client.get("/api/billing/status").json()["ai"] == {"limit": 2, "used": 2}


def test_free_reflection_is_basic_and_marked_locked(user_client, billing):
    setf(anthropic_api_key="k")
    r = user_client.get("/api/reflection?period=month&end=2026-03-31").json()
    assert r["engine"] == "basic" and r["ai_locked"] is True


# ---- subscriptions ----

def test_monthly_subscription_flow(user_client, billing):
    sub, r = subscribe(user_client)
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["pro"] is True and s["plan"] == "monthly" and s["period_end"]
    assert user_client.get("/api/year/2026").status_code == 200
    assert billing[0][2]["plan_id"] == "plan_m" and billing[0][2]["notes"]["user_id"]


def test_bad_signature_and_foreign_refs_rejected(user_client, billing):
    sub = user_client.post("/api/billing/checkout", json={"plan": "yearly"}).json()["subscription_id"]
    bad = user_client.post("/api/billing/verify", json={"razorpay_payment_id": "pay_1", "razorpay_subscription_id": sub, "razorpay_signature": "nope"})
    assert bad.status_code == 400 and pro(user_client) is False
    other = TestClient(app)
    login(other, "other@example.com")
    sig = sign(SECRET, f"pay_1|{sub}")
    assert other.post("/api/billing/verify", json={"razorpay_payment_id": "pay_1", "razorpay_subscription_id": sub, "razorpay_signature": sig}).status_code == 404
    assert pro(other) is False


def test_cannot_double_subscribe_and_cancel_keeps_access(user_client, billing):
    subscribe(user_client)
    assert user_client.post("/api/billing/checkout", json={"plan": "yearly"}).status_code == 400
    c = user_client.post("/api/billing/cancel").json()
    assert c["cancel_at_period_end"] is True and c["pro"] is True
    assert any(p.endswith("/cancel") and j == {"cancel_at_cycle_end": 1} for _, p, j in billing)
    assert user_client.post("/api/billing/checkout", json={"plan": "yearly"}).status_code == 200  # may switch once cancelled


def test_access_ends_when_the_paid_period_does(user_client, billing):
    subscribe(user_client)
    from app.db import SessionLocal
    from app.models import PlanRecord
    with SessionLocal() as db:
        r = db.query(PlanRecord).one()
        r.period_end = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert pro(user_client) is False and user_client.get("/api/year/2026").status_code == 402


# ---- webhook ----

def test_webhook_rejects_bad_signature(client, billing):
    assert webhook(client, "subscription.charged", {}, secret="wrong").status_code == 400


def test_webhook_renewal_extends_access_and_is_idempotent(user_client, billing):
    sub, _ = subscribe(user_client)
    end = int(time.time()) + 60 * 86400
    payload = {"subscription": {"entity": {"id": sub, "plan_id": "plan_m", "status": "active", "current_end": end}}}
    anon = TestClient(app)
    assert webhook(anon, "subscription.charged", payload, eid="evt_1").json() == {"ok": True}
    assert webhook(anon, "subscription.charged", payload, eid="evt_1").json()["duplicate"] is True
    assert datetime.fromisoformat(user_client.get("/api/billing/status").json()["period_end"]).timestamp() == pytest.approx(end, abs=2)


def test_webhook_cancel_and_halt_do_not_cut_paid_time(user_client, billing):
    sub, _ = subscribe(user_client)
    anon = TestClient(app)
    for ev, st in (("subscription.halted", "halted"), ("subscription.cancelled", "cancelled")):
        webhook(anon, ev, {"subscription": {"entity": {"id": sub, "plan_id": "plan_m", "status": st}}})
    s = user_client.get("/api/billing/status").json()
    assert s["status"] == "cancelled" and s["cancel_at_period_end"] is True and s["pro"] is True


def test_webhook_unknown_subscription_is_ignored(client, billing):
    r = webhook(client, "subscription.charged", {"subscription": {"entity": {"id": "sub_nope", "status": "active", "current_end": 9999999999}}})
    assert r.status_code == 200


def test_yearly_plan_mapped_from_razorpay_plan_id(user_client, billing):
    sub = user_client.post("/api/billing/checkout", json={"plan": "yearly"}).json()["subscription_id"]
    webhook(TestClient(app), "subscription.activated", {"subscription": {"entity": {"id": sub, "plan_id": "plan_y", "status": "active", "current_end": int(time.time()) + 86400 * 365}}})
    assert user_client.get("/api/billing/status").json()["plan"] == "yearly"


# ---- lifetime ----

def test_lifetime_by_checkout_signature(user_client, billing):
    o = user_client.post("/api/billing/checkout", json={"plan": "lifetime"}).json()
    assert o["kind"] == "order" and o["amount"] == settings.price_lifetime * 100
    r = user_client.post("/api/billing/verify", json={"razorpay_payment_id": "pay_9", "razorpay_order_id": o["order_id"], "razorpay_signature": sign(SECRET, f"{o['order_id']}|pay_9")})
    assert r.json()["plan"] == "lifetime" and r.json()["period_end"] is None and r.json()["pro"] is True
    assert user_client.post("/api/billing/checkout", json={"plan": "monthly"}).status_code == 400


def test_lifetime_by_webhook_checks_amount_and_refund_revokes(user_client, billing):
    o = user_client.post("/api/billing/checkout", json={"plan": "lifetime"}).json()
    anon = TestClient(app)
    webhook(anon, "order.paid", {"order": {"entity": {"id": o["order_id"], "amount_paid": 100}}})
    assert pro(user_client) is False  # underpaid
    webhook(anon, "order.paid", {"order": {"entity": {"id": o["order_id"], "amount_paid": o["amount"]}}})
    assert pro(user_client) is True
    webhook(anon, "refund.processed", {"payment": {"entity": {"order_id": o["order_id"]}}, "refund": {"entity": {"amount": o["amount"]}}})
    assert pro(user_client) is False


# ---- export ----

def test_export_csv_for_pro(user_client, billing):
    setf(pro_emails="sachin@example.com")
    user_client.put(f"/api/days/{D}/sankalps/s4", json={"done": True, "qty": 12, "note": "Gita"})
    user_client.post("/api/expenses", json={"date": D, "amount": 40, "category": "Food", "note": "tea"})
    r = user_client.get("/api/export.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "checkin,2026-03-10,Read a few pages of wisdom literature,1,12.0,,Gita" in r.text and "expense,2026-03-10,,,40.0,Food,tea" in r.text
