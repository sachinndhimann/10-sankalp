from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from .. import auth
from ..config import settings
from ..db import get_db
from ..models import User
from ..schemas import DevLogin, GoogleLogin, UserOut

router = APIRouter(prefix="/api", tags=["auth"])


def _out(u: User) -> UserOut:
    return UserOut(id=u.id, email=u.email, name=u.name, picture=u.picture)


@router.get("/auth/config")
def auth_config():
    """What the sign-in screen needs: the public Google client id and whether dev login is on."""
    return {"google_client_id": settings.google_client_id, "dev_login": settings.allow_dev_login}


@router.post("/auth/google", response_model=UserOut)
def login_google(body: GoogleLogin, response: Response, db: Session = Depends(get_db)):
    claims = auth.verify_google_token(body.credential)
    user = auth.upsert_user(db, claims["sub"], claims.get("email", ""), claims.get("name", ""), claims.get("picture", ""))
    auth.set_session(response, user)
    return _out(user)


@router.post("/auth/dev", response_model=UserOut)
def login_dev(body: DevLogin, response: Response, db: Session = Depends(get_db)):
    """Local development only: sign in with just an email. Off unless ALLOW_DEV_LOGIN=1."""
    if not settings.allow_dev_login:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found")
    user = auth.upsert_user(db, "dev:" + body.email.lower(), body.email, body.name or body.email.split("@")[0], "")
    auth.set_session(response, user)
    return _out(user)


@router.post("/auth/logout", status_code=204)
def logout(response: Response):
    auth.clear_session(response)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(auth.current_user)):
    return _out(user)
