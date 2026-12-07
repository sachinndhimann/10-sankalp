"""Google sign-in and session cookies.

The browser signs in with Google Identity Services and sends us the ID token
(a JWT signed by Google). We verify it against GOOGLE_CLIENT_ID, find or create
the user, and set an HttpOnly session cookie signed with SECRET_KEY.
"""
from fastapi import Depends, HTTPException, Request, Response, status
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import User

COOKIE = "sankalp_session"
_serializer = URLSafeTimedSerializer(settings.secret_key, salt="sankalp-session")


def verify_google_token(credential: str) -> dict:
    """Return the verified token claims, or raise 401. Split out so tests can replace it."""
    from google.auth.exceptions import TransportError
    from google.auth.transport import requests as google_requests
    from google.oauth2 import id_token

    if not settings.google_client_id:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Google sign-in is not configured (GOOGLE_CLIENT_ID)")
    try:
        claims = id_token.verify_oauth2_token(credential, google_requests.Request(), settings.google_client_id)
    except TransportError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not reach Google to check the sign-in") from exc
    except ValueError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid Google credential") from exc
    if not claims.get("email_verified", False):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Google account email is not verified")
    return claims


def upsert_user(db: Session, sub: str, email: str, name: str, picture: str) -> User:
    user = db.scalar(select(User).where(User.google_sub == sub))
    if user is None:
        user = User(google_sub=sub, email=email, name=name, picture=picture)
        db.add(user)
    else:
        user.email, user.name, user.picture = email, name or user.name, picture or user.picture
    db.commit()
    db.refresh(user)
    return user


def set_session(response: Response, user: User) -> None:
    response.set_cookie(
        COOKIE,
        _serializer.dumps({"uid": user.id}),
        max_age=settings.session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def clear_session(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/")


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(COOKIE)
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    try:
        data = _serializer.loads(token, max_age=settings.session_days * 86400)
    except (BadSignature, SignatureExpired) as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired") from exc
    user = db.get(User, data.get("uid"))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in")
    return user
