import base64
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi.testclient import TestClient

from app import mailer, webpush
from app.config import settings
from app.main import app
from app.routers import push
from tests.conftest import login

CB = "https://claude.ai/api/mcp/auth_callback"


# ---- status ----

def test_status_reports_config_without_secrets(client):
    s = client.get("/api/status").json()
    assert s["database"] is True and s["google_sign_in"] is True and s["oauth_for_mcp"] is True
    assert "secret" not in json.dumps(s).replace("secret_key", "").replace("cron_secret", "")


# ---- web push ----

@pytest.fixture
def vapid():
    object.__setattr__(settings, "vapid_private_key", webpush.generate_private_key())
    object.__setattr__(settings, "vapid_subject", "mailto:test@example.com")
    yield
    object.__setattr__(settings, "vapid_private_key", "")
    object.__setattr__(settings, "vapid_subject", "")


def make_ua():
    key = ec.generate_private_key(ec.SECP256R1())
    pub = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return key, pub, b"A" * 16


def decrypt_as_browser(body: bytes, ua_key, ua_pub: bytes, auth: bytes) -> bytes:
    """RFC 8291 from the receiving side, to prove our encryption is what a push service and browser expect."""
    salt, idlen = body[:16], body[20]
    as_pub, ct = body[21:21 + idlen], body[21 + idlen:]
    shared = ua_key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = HKDF(hashes.SHA256(), 32, auth, b"WebPush: info\x00" + ua_pub + as_pub).derive(shared)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\x00").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\x00").derive(ikm)
    pt = AESGCM(cek).decrypt(nonce, ct, None)
    assert pt[-1:] == b"\x02"
    return pt[:-1]


def test_payload_encryption_round_trip():
    key, pub, auth = make_ua()
    body = webpush.encrypt(b'{"title":"hi"}', webpush.b64e(pub), webpush.b64e(auth))
    assert int.from_bytes(body[16:20], "big") == 4096
    assert decrypt_as_browser(body, key, pub, auth) == b'{"title":"hi"}'


def test_vapid_header_is_a_valid_es256_jwt(vapid):
    h = webpush._vapid_header("https://fcm.googleapis.com/fcm/send/abc")
    jwt = re.search(r"t=([\w.-]+)", h)[1]
    head, claims, sig = jwt.split(".")
    c = json.loads(webpush.b64d(claims))
    assert c["aud"] == "https://fcm.googleapis.com" and c["sub"] == "mailto:test@example.com" and c["exp"] > datetime.now().timestamp()
    pubkey = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), webpush.b64d(webpush.public_key()))
    raw = webpush.b64d(sig)
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    pubkey.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")), f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    assert h.endswith("k=" + webpush.public_key())


def subscribe(c, endpoint="https://push.example.com/send/abc"):
    _, pub, auth = make_ua()
    return c.post("/api/push/subscribe", json={"endpoint": endpoint, "p256dh": webpush.b64e(pub), "auth": webpush.b64e(auth)})


def test_subscribe_needs_vapid_then_works(user_client, vapid):
    assert user_client.get("/api/push/config").json()["public_key"] == webpush.public_key()
    assert subscribe(user_client).status_code == 201
    assert subscribe(user_client).status_code == 201  # same endpoint again is an update, not a duplicate
    assert subscribe(user_client, "http://insecure.example.com/x").status_code == 422


def test_subscribe_refused_without_vapid(user_client):
    assert subscribe(user_client).status_code == 503


def test_reminder_job(user_client, vapid, monkeypatch):
    sent = []
    monkeypatch.setattr(webpush, "send", lambda e, p, a, payload, ttl=3600: sent.append(payload) or "ok")
    subscribe(user_client)
    user_client.put("/api/prefs", json={"tz": "Asia/Kolkata", "reminder_enabled": True, "reminder_time": "21:00"})
    from app.db import SessionLocal
    at = lambda h, m: datetime(2026, 3, 10, h, m, tzinfo=timezone.utc) - timedelta(hours=5, minutes=30)  # IST wall time h:m
    with SessionLocal() as db:
        assert push.run_reminders(db, at(20, 0))["push"] == 0      # too early
        assert push.run_reminders(db, at(21, 10))["push"] == 1     # in the window
        assert push.run_reminders(db, at(21, 40))["push"] == 0     # already sent today
        assert push.run_reminders(db, at(23, 59))["push"] == 0     # window is over anyway
    assert len(sent) == 1 and "Ten Sankalps" in sent[0]["title"]


def test_reminder_skipped_when_day_already_logged(user_client, vapid, monkeypatch):
    monkeypatch.setattr(webpush, "send", lambda *a, **k: "ok")
    subscribe(user_client)
    user_client.put("/api/prefs", json={"tz": "UTC", "reminder_enabled": True, "reminder_time": "21:00"})
    user_client.put("/api/days/2026-03-10/sankalps/s1", json={"done": True})
    from app.db import SessionLocal
    with SessionLocal() as db:
        assert push.run_reminders(db, datetime(2026, 3, 10, 21, 5, tzinfo=timezone.utc))["push"] == 0


def test_dead_subscription_is_removed_and_email_used(user_client, vapid, monkeypatch):
    monkeypatch.setattr(webpush, "send", lambda *a, **k: "gone")
    mails = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, text: mails.append(to) or True)
    subscribe(user_client)
    user_client.put("/api/prefs", json={"tz": "UTC", "reminder_enabled": True, "reminder_time": "21:00"})
    from app.db import SessionLocal
    from app.models import PushSubscription
    with SessionLocal() as db:
        out = push.run_reminders(db, datetime(2026, 3, 10, 21, 5, tzinfo=timezone.utc))
        assert out["email"] == 1 and mails == ["sachin@example.com"]
        assert db.query(PushSubscription).count() == 0


def test_cron_endpoint_auth(client):
    assert client.post("/api/cron/reminders").status_code == 503  # no CRON_SECRET configured
    object.__setattr__(settings, "cron_secret", "s3cret")
    try:
        assert client.post("/api/cron/reminders", headers={"Authorization": "Bearer wrong"}).status_code == 401
        assert client.get("/api/cron/reminders", headers={"Authorization": "Bearer s3cret"}).json()["checked"] == 0
    finally:
        object.__setattr__(settings, "cron_secret", "")


# ---- OAuth for MCP ----

def pkce():
    v = base64.urlsafe_b64encode(b"v" * 40).rstrip(b"=").decode()
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def register(c, uris=(CB,)):
    return c.post("/api/oauth/register", json={"client_name": "Claude", "redirect_uris": list(uris)})


def authorize(c, client_id, challenge, redirect=CB, state="xyz"):
    return c.get("/api/oauth/authorize", params={"response_type": "code", "client_id": client_id, "redirect_uri": redirect, "code_challenge": challenge,
                                                 "code_challenge_method": "S256", "state": state}, follow_redirects=False)


def approve(c, page, decision="allow"):
    txn = re.search(r'name="txn" value="([^"]+)"', page.text.replace("&#x27;", "'"))[1]
    return c.post("/api/oauth/authorize", data={"txn": txn, "decision": decision}, follow_redirects=False)


def get_code(c, challenge):
    cid = register(c).json()["client_id"]
    r = approve(c, authorize(c, cid, challenge))
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert q["state"] == ["xyz"]
    return cid, q["code"][0]


def exchange(c, cid, code, verifier, redirect=CB):
    return c.post("/api/oauth/token", data={"grant_type": "authorization_code", "code": code, "client_id": cid, "redirect_uri": redirect, "code_verifier": verifier})


def test_discovery_documents(client):
    pr = client.get("/.well-known/oauth-protected-resource").json()
    as_ = client.get("/.well-known/oauth-authorization-server").json()
    assert pr["resource"].endswith("/api/mcp") and pr["authorization_servers"] == [as_["issuer"]]
    assert as_["code_challenge_methods_supported"] == ["S256"] and as_["registration_endpoint"].endswith("/api/oauth/register")


def test_mcp_401_points_to_metadata(client):
    r = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert r.status_code == 401 and 'resource_metadata="http' in r.headers["www-authenticate"] and "/.well-known/oauth-protected-resource" in r.headers["www-authenticate"]


def test_registration_validates_redirects(client):
    assert register(client, ["http://evil.example.com/cb"]).status_code == 400
    assert register(client, ["http://localhost:6274/cb"]).status_code == 201


def test_full_oauth_flow_and_mcp_call(user_client):
    v, ch = pkce()
    cid, code = get_code(user_client, ch)
    r = exchange(user_client, cid, code, v)
    assert r.status_code == 200, r.text
    tok = r.json()
    assert tok["token_type"] == "Bearer" and tok["expires_in"] == 3600 and tok["refresh_token"]
    anon = TestClient(app)
    ok = anon.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "add_expense", "arguments": {"amount": 33, "date": "2026-03-10"}}},
                   headers={"Authorization": "Bearer " + tok["access_token"]})
    assert ok.json()["result"]["isError"] is False
    assert user_client.get("/api/expenses?month=2026-03").json()["total"] == 33  # tied to the person who approved
    # OAuth tokens work for MCP; they cannot mint personal tokens
    assert anon.post("/api/tokens", json={}, headers={"Authorization": "Bearer " + tok["access_token"]}).status_code == 401
    # refresh rotates
    r2 = user_client.post("/api/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"], "client_id": cid}).json()
    assert r2["access_token"] != tok["access_token"]
    assert anon.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": "Bearer " + tok["access_token"]}).status_code == 401
    assert user_client.post("/api/oauth/token", data={"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]}).status_code == 400  # old refresh token is dead
    assert anon.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": "Bearer " + r2["access_token"]}).status_code == 200


def test_wrong_pkce_verifier_and_code_reuse(user_client):
    v, ch = pkce()
    cid, code = get_code(user_client, ch)
    assert exchange(user_client, cid, code, "w" * 50).status_code == 400
    assert exchange(user_client, cid, code, v).status_code == 400  # the code is single-use even after a failed try
    v2, ch2 = pkce()
    cid2, code2 = get_code(user_client, ch2)
    assert exchange(user_client, cid2, code2, v2).status_code == 200
    assert exchange(user_client, cid2, code2, v2).status_code == 400  # replay
    assert user_client.get("/api/oauth/grants").json() == []  # replay revoked what the code had produced


def test_code_bound_to_redirect_and_client(user_client):
    v, ch = pkce()
    cid, code = get_code(user_client, ch)
    assert exchange(user_client, cid, code, v, redirect="https://claude.ai/other").status_code == 400


def test_authorize_rejects_unknown_redirect_and_missing_pkce(user_client):
    cid = register(user_client).json()["client_id"]
    assert authorize(user_client, cid, pkce()[1], redirect="https://evil.example.com/cb").status_code == 400
    r = user_client.get("/api/oauth/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": CB}, follow_redirects=False)
    assert r.status_code == 303 and "error=invalid_request" in r.headers["location"]


def test_authorize_sends_signed_out_people_to_sign_in(client):
    cid = register(client).json()["client_id"]
    r = authorize(client, cid, pkce()[1])
    assert r.status_code == 302 and r.headers["location"].startswith("/?next=%2Fapi%2Foauth%2Fauthorize%3F")


def test_deny_and_cross_user_transaction(user_client):
    cid = register(user_client).json()["client_id"]
    page = authorize(user_client, cid, pkce()[1])
    r = approve(user_client, page, "deny")
    assert "error=access_denied" in r.headers["location"] and "state=xyz" in r.headers["location"]
    # a transaction started by one person cannot be approved by another
    txn = re.search(r'name="txn" value="([^"]+)"', page.text.replace("&#x27;", "'"))[1]
    other = TestClient(app)
    login(other, "other@example.com")
    assert other.post("/api/oauth/authorize", data={"txn": txn, "decision": "allow"}, follow_redirects=False).status_code == 400


def test_revoking_a_connected_app(user_client):
    v, ch = pkce()
    cid, code = get_code(user_client, ch)
    tok = exchange(user_client, cid, code, v).json()
    g = user_client.get("/api/oauth/grants").json()
    assert len(g) == 1 and g[0]["client_name"] == "Claude"
    assert user_client.delete(f"/api/oauth/grants/{g[0]['id']}").status_code == 204
    assert TestClient(app).post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": "Bearer " + tok["access_token"]}).status_code == 401


def test_expired_access_token(user_client):
    v, ch = pkce()
    cid, code = get_code(user_client, ch)
    tok = exchange(user_client, cid, code, v).json()
    from app.db import SessionLocal
    from app.models import OAuthGrant
    with SessionLocal() as db:
        g = db.query(OAuthGrant).one()
        g.access_expires = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    assert TestClient(app).post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers={"Authorization": "Bearer " + tok["access_token"]}).status_code == 401
