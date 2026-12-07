"""OAuth 2.1 for the MCP endpoint, so Claude.ai (and other MCP clients) can connect without a hand-made token.

Implements what the MCP authorization spec asks of a server: protected-resource metadata (RFC 9728), authorization-server
metadata (RFC 8414), dynamic client registration (RFC 7591), and the authorization-code flow with PKCE (S256 only) plus
rotating refresh tokens. The person approves on a consent page after signing in with Google as usual; the access token
that comes out is tied to that person.
"""
import base64
import hashlib
import html
import json
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, quote, urlencode, urlparse, urlunparse

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import auth, entitlements
from ..config import settings
from ..db import get_db
from ..models import OAuthClient, OAuthCode, OAuthGrant, User

router = APIRouter(tags=["oauth"])
_txn = URLSafeTimedSerializer(settings.secret_key, salt="sankalp-oauth-txn")
ACCESS_SECONDS, REFRESH_DAYS, CODE_SECONDS, MAX_CLIENTS = 3600, 90, 600, 2000
SCOPE = "sankalp"


def base_url(request: Request) -> str:
    """The public address of this app: PUBLIC_URL if set, otherwise from the proxy's forwarded headers."""
    if settings.public_url:
        return settings.public_url
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = request.headers.get("x-forwarded-host", request.headers.get("host", request.url.netloc)).split(",")[0].strip()
    return f"{proto}://{host}"


def _hash(v: str) -> str:
    return hashlib.sha256(v.encode()).hexdigest()


# ---- discovery ----------------------------------------------------------------------------------------------------

def resource_metadata(request: Request) -> dict:
    b = base_url(request)
    return {"resource": b + "/api/mcp", "authorization_servers": [b], "bearer_methods_supported": ["header"], "scopes_supported": [SCOPE],
            "resource_name": "Ten Sankalps"}


def server_metadata(request: Request) -> dict:
    b = base_url(request)
    return {"issuer": b, "authorization_endpoint": b + "/api/oauth/authorize", "token_endpoint": b + "/api/oauth/token",
            "registration_endpoint": b + "/api/oauth/register", "scopes_supported": [SCOPE], "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"], "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"]}


@router.get("/.well-known/oauth-protected-resource", include_in_schema=False)
@router.get("/.well-known/oauth-protected-resource/api/mcp", include_in_schema=False)
@router.get("/api/oauth/protected-resource", include_in_schema=False)
def protected_resource(request: Request):
    return resource_metadata(request)


@router.get("/.well-known/oauth-authorization-server", include_in_schema=False)
@router.get("/.well-known/oauth-authorization-server/api/oauth", include_in_schema=False)
@router.get("/api/oauth/server-metadata", include_in_schema=False)
def authorization_server(request: Request):
    return server_metadata(request)


# ---- dynamic client registration ----------------------------------------------------------------------------------

class Registration(BaseModel):
    client_name: str = Field(default="MCP client", max_length=120)
    redirect_uris: list[str] = Field(min_length=1, max_length=10)


def _valid_redirect(uri: str) -> bool:
    u = urlparse(uri)
    if u.fragment or not u.netloc or len(uri) > 1000:
        return False
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1", "::1"))


@router.post("/api/oauth/register", status_code=201)
def register(body: Registration, db: Session = Depends(get_db)):
    if not all(_valid_redirect(u) for u in body.redirect_uris):
        return JSONResponse({"error": "invalid_redirect_uri", "error_description": "Redirect URIs must be https (or http on localhost)"}, status_code=400)
    if (db.scalar(select(func.count()).select_from(OAuthClient)) or 0) >= MAX_CLIENTS:
        return JSONResponse({"error": "temporarily_unavailable"}, status_code=503)
    c = OAuthClient(client_id="sc_" + secrets.token_urlsafe(18), name=body.client_name.strip()[:120] or "MCP client", redirect_uris=json.dumps(body.redirect_uris))
    db.add(c)
    db.commit()
    return {"client_id": c.client_id, "client_name": c.name, "redirect_uris": body.redirect_uris, "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": SCOPE}


# ---- authorization ------------------------------------------------------------------------------------------------

def _page(title: str, body: str, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>body{{font:17px/1.5 system-ui,sans-serif;background:#fbf0e5;color:#2a1a0c;margin:0;display:grid;place-items:center;min-height:100vh}}
main{{background:#fffbf6;border:1px solid #f0e1cf;border-radius:24px;padding:28px;max-width:440px;margin:16px;box-shadow:0 8px 30px rgba(170,110,50,.12)}}
h1{{font-size:22px;margin:0 0 8px}}button{{font:inherit;font-weight:700;border-radius:14px;padding:12px 20px;border:0;cursor:pointer;min-height:46px}}
.a{{background:linear-gradient(#e28d12,#cb7404);color:#fff}}.d{{background:none;color:#7d6650;border:2px solid #f0e1cf}}ul{{padding-left:20px}}.m{{color:#7d6650;font-size:15px}}</style>
<main>{body}</main></html>""", status_code=status_code, headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY"})


def _client(db: Session, client_id: str, redirect_uri: str) -> OAuthClient | None:
    c = db.get(OAuthClient, client_id)
    return c if c and redirect_uri in json.loads(c.redirect_uris) else None


def _redirect(uri: str, **params) -> RedirectResponse:
    u = urlparse(uri)
    q = [*parse_qsl(u.query), *[(k, v) for k, v in params.items() if v is not None]]
    return RedirectResponse(urlunparse(u._replace(query=urlencode(q))), status_code=303, headers={"Cache-Control": "no-store"})


@router.get("/api/oauth/authorize", include_in_schema=False)
def authorize(request: Request, response_type: str = "", client_id: str = "", redirect_uri: str = "", code_challenge: str = "",
              code_challenge_method: str = "", state: str = "", db: Session = Depends(get_db)):
    client = _client(db, client_id, redirect_uri)
    if client is None:
        return _page("Cannot connect", "<h1>Cannot connect</h1><p>This app is not registered, or its return address does not match.</p>", 400)
    if response_type != "code" or code_challenge_method != "S256" or not (43 <= len(code_challenge) <= 128):
        return _redirect(redirect_uri, error="invalid_request", error_description="Needs response_type=code and PKCE S256", state=state or None)
    try:
        user = auth.cookie_user(request, db)
    except HTTPException:  # not signed in: sign in with the app, then come back here
        return RedirectResponse("/?next=" + quote(request.url.path + "?" + request.url.query, safe=""), status_code=302, headers={"Cache-Control": "no-store"})
    if not entitlements.has_pro(db, user):
        return _page("Pro needed", f"""<h1>Ten Sankalps Pro needed</h1><p>Connecting AI tools such as {html.escape(client.name)} is a Pro feature.</p>
<p><a href="/#pro"><button class="a">See Pro plans</button></a></p><p class="m">After upgrading, start the connection again from {html.escape(client.name)}.</p>""")
    txn = _txn.dumps({"c": client_id, "r": redirect_uri, "ch": code_challenge, "s": state, "u": user.id})
    return _page("Connect to Ten Sankalps", f"""<h1>Connect {html.escape(client.name)}?</h1>
<p class="m">Signed in as <b>{html.escape(user.email)}</b></p>
<p><b>{html.escape(client.name)}</b> will be able to:</p><ul><li>read your sankalps, progress, diary, expenses and notes</li><li>log check-ins, expenses, diary lines and wisdom lines for you</li></ul>
<p class="m">After you choose, you will be sent back to <b>{html.escape(urlparse(redirect_uri).netloc)}</b>. Only allow this if you started the connection yourself.</p>
<p class="m">You can disconnect it any time in the app under More, AI tools.</p>
<form method="post" action="/api/oauth/authorize"><input type="hidden" name="txn" value="{html.escape(txn)}">
<button class="a" name="decision" value="allow">Allow</button> <button class="d" name="decision" value="deny">Cancel</button></form>""")


@router.post("/api/oauth/authorize", include_in_schema=False)
def authorize_decision(request: Request, txn: str = Form(), decision: str = Form(), db: Session = Depends(get_db)):
    user = auth.cookie_user(request, db)
    try:
        t = _txn.loads(txn, max_age=CODE_SECONDS)
    except (BadSignature, SignatureExpired):
        return _page("Expired", "<h1>This request expired</h1><p>Go back to the app you were connecting and try again.</p>", 400)
    if t["u"] != user.id or _client(db, t["c"], t["r"]) is None:
        return _page("Cannot connect", "<h1>Cannot connect</h1><p>This request does not match your sign-in.</p>", 400)
    if decision != "allow":
        return _redirect(t["r"], error="access_denied", state=t["s"] or None)
    code = secrets.token_urlsafe(32)
    db.add(OAuthCode(code_hash=_hash(code), client_id=t["c"], user_id=user.id, redirect_uri=t["r"], code_challenge=t["ch"],
                     expires_at=datetime.now(timezone.utc) + timedelta(seconds=CODE_SECONDS)))
    db.commit()
    return _redirect(t["r"], code=code, state=t["s"] or None)


# ---- tokens -------------------------------------------------------------------------------------------------------

def _err(error: str, desc: str = "", code: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, **({"error_description": desc} if desc else {})}, status_code=code, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


def _issue(db: Session, user_id: int, client: OAuthClient, grant: OAuthGrant | None = None) -> JSONResponse:
    now = datetime.now(timezone.utc)
    access, refresh = "sk_sankalp_oa_" + secrets.token_urlsafe(32), "sk_sankalp_rt_" + secrets.token_urlsafe(32)
    if grant is None:
        grant = OAuthGrant(user_id=user_id, client_id=client.client_id, client_name=client.name)
        db.add(grant)
    grant.access_hash, grant.refresh_hash = _hash(access), _hash(refresh)
    grant.access_expires, grant.refresh_expires = now + timedelta(seconds=ACCESS_SECONDS), now + timedelta(days=REFRESH_DAYS)
    db.commit()
    return JSONResponse({"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SECONDS, "refresh_token": refresh, "scope": SCOPE},
                        headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


@router.post("/api/oauth/token", include_in_schema=False)
def token(grant_type: str = Form(""), code: str = Form(""), redirect_uri: str = Form(""), client_id: str = Form(""), code_verifier: str = Form(""),
          refresh_token: str = Form(""), db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    if grant_type == "authorization_code":
        row = db.get(OAuthCode, _hash(code)) if code else None
        if row is None or row.used or auth.as_utc(row.expires_at) < now:
            if row is not None and row.used:  # a replayed code: revoke what it produced
                for g in db.scalars(select(OAuthGrant).where(OAuthGrant.user_id == row.user_id, OAuthGrant.client_id == row.client_id)).all():
                    db.delete(g)
                db.commit()
            return _err("invalid_grant", "The code is invalid, used or expired")
        row.used = True
        db.commit()
        if row.client_id != client_id or row.redirect_uri != redirect_uri:
            return _err("invalid_grant", "client_id or redirect_uri does not match")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest()).rstrip(b"=").decode()
        if not code_verifier or not secrets.compare_digest(challenge, row.code_challenge):
            return _err("invalid_grant", "PKCE verification failed")
        return _issue(db, row.user_id, db.get(OAuthClient, client_id))
    if grant_type == "refresh_token":
        g = db.scalar(select(OAuthGrant).where(OAuthGrant.refresh_hash == _hash(refresh_token))) if refresh_token else None
        if g is None or auth.as_utc(g.refresh_expires) < now or (client_id and g.client_id != client_id):
            return _err("invalid_grant", "The refresh token is invalid or expired")
        return _issue(db, g.user_id, db.get(OAuthClient, g.client_id), g)
    return _err("unsupported_grant_type")


# ---- connected apps (managed in the web app) ----------------------------------------------------------------------

@router.get("/api/oauth/grants")
def grants(user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    return [{"id": g.id, "client_name": g.client_name, "created_at": g.created_at, "last_used_at": g.last_used_at}
            for g in db.scalars(select(OAuthGrant).where(OAuthGrant.user_id == user.id).order_by(OAuthGrant.id.desc()))]


@router.delete("/api/oauth/grants/{gid}", status_code=204)
def revoke(gid: int, user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    g = db.get(OAuthGrant, gid)
    if g is None or g.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(g)
    db.commit()
    return Response(status_code=204)
