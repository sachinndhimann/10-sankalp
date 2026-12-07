from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user
from ..db import get_db
from ..models import Checkin, DiaryEntry, User
from ..sankalps import SANKALP_IDS, SANKALPS
from ..schemas import CheckinOut, CheckinUpdate, DateStr, DiaryUpdate

router = APIRouter(prefix="/api", tags=["days"])


@router.get("/sankalps")
def list_sankalps():
    return SANKALPS


@router.get("/days")
def get_days(start: DateStr = Query(), end: DateStr = Query(), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Every day in [start, end] that has data: {date: {c: {sid: true}, n: {sid: note}, q: {sid: qty}, diary}}."""
    out: dict[str, dict] = {}
    rows = db.scalars(select(Checkin).where(Checkin.user_id == user.id, Checkin.date >= start, Checkin.date <= end))
    for r in rows:
        d = out.setdefault(r.date, {"c": {}, "n": {}, "q": {}})
        if r.done:
            d["c"][r.sankalp_id] = True
        if r.note:
            d["n"][r.sankalp_id] = r.note
        if r.qty is not None:
            d["q"][r.sankalp_id] = r.qty
    for e in db.scalars(select(DiaryEntry).where(DiaryEntry.user_id == user.id, DiaryEntry.date >= start, DiaryEntry.date <= end)):
        if e.text:
            out.setdefault(e.date, {"c": {}, "n": {}, "q": {}})["diary"] = e.text
    return out


def upsert_checkin(db: Session, user_id: int, date: str, sid: str, body: CheckinUpdate) -> Checkin:
    row = db.scalar(select(Checkin).where(Checkin.user_id == user_id, Checkin.date == date, Checkin.sankalp_id == sid))
    if row is None:
        row = Checkin(user_id=user_id, date=date, sankalp_id=sid, done=False, note="")
        db.add(row)
        db.flush()  # autoflush is off: make the row visible to later lookups in the same request
    if body.done is not None:
        row.done = body.done
    if body.note is not None:
        row.note = body.note
    if body.clear_qty:
        row.qty = None
    elif body.qty is not None:
        row.qty = body.qty
    return row


@router.put("/days/{date}/sankalps/{sankalp_id}", response_model=CheckinOut)
def update_checkin(date: DateStr, sankalp_id: str, body: CheckinUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if sankalp_id not in SANKALP_IDS:
        raise HTTPException(404, "Unknown sankalp")
    row = upsert_checkin(db, user.id, date, sankalp_id, body)
    db.commit()
    return CheckinOut(date=row.date, sankalp_id=row.sankalp_id, done=row.done, note=row.note, qty=row.qty)


def upsert_diary(db: Session, user_id: int, date: str, text: str) -> DiaryEntry:
    row = db.scalar(select(DiaryEntry).where(DiaryEntry.user_id == user_id, DiaryEntry.date == date))
    if row is None:
        row = DiaryEntry(user_id=user_id, date=date, text=text)
        db.add(row)
    else:
        row.text = text
    return row


@router.get("/days/{date}/diary")
def get_diary(date: DateStr, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.scalar(select(DiaryEntry).where(DiaryEntry.user_id == user.id, DiaryEntry.date == date))
    return {"date": date, "text": row.text if row else ""}


@router.put("/days/{date}/diary")
def put_diary(date: DateStr, body: DiaryUpdate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    upsert_diary(db, user.id, date, body.text)
    db.commit()
    return {"date": date, "text": body.text}
