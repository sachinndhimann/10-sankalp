"""Backup and restore, in the same JSON shape the first (browser-only) version of the app used:

{"YYYY-MM": {"d": {"YYYY-MM-DD": {"c": {"s1": true}, "n": {"s4": "note"}, "q": {"s4": 10}, "diary": "..."}},
             "exp": [{"id", "date", "amt", "cat", "note"}],
             "food": {"add": "...", "cut": "..."}}}
"""
import re
import uuid

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user
from ..db import get_db
from ..models import Checkin, DiaryEntry, Expense, FoodPlan, User
from ..sankalps import EXPENSE_CATEGORIES, SANKALP_IDS
from ..schemas import CheckinUpdate
from .days import upsert_checkin, upsert_diary
from .expenses import upsert_food

router = APIRouter(prefix="/api", tags=["backup"])
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
DAY = re.compile(r"^\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")


def export_user(db: Session, user_id: int) -> dict:
    out: dict[str, dict] = {}
    month = lambda k: out.setdefault(k[:7], {"d": {}, "exp": [], "food": {}})
    for r in db.scalars(select(Checkin).where(Checkin.user_id == user_id)):
        d = month(r.date)["d"].setdefault(r.date, {"c": {}, "n": {}, "q": {}})
        if r.done:
            d["c"][r.sankalp_id] = True
        if r.note:
            d["n"][r.sankalp_id] = r.note
        if r.qty is not None:
            d["q"][r.sankalp_id] = r.qty
    for e in db.scalars(select(DiaryEntry).where(DiaryEntry.user_id == user_id)):
        if e.text:
            month(e.date)["d"].setdefault(e.date, {"c": {}, "n": {}, "q": {}})["diary"] = e.text
    for e in db.scalars(select(Expense).where(Expense.user_id == user_id).order_by(Expense.created_at)):
        month(e.date)["exp"].append({"id": e.id, "date": e.date, "amt": e.amount, "cat": e.category, "note": e.note})
    for f in db.scalars(select(FoodPlan).where(FoodPlan.user_id == user_id)):
        if f.add or f.cut:
            month(f.month + "-01")["food"] = {"add": f.add, "cut": f.cut}
    return dict(sorted(out.items()))


@router.get("/backup")
def get_backup(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return export_user(db, user.id)


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 0 <= f <= 1e9 else None


@router.post("/backup/restore")
def restore(data: dict = Body(...), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Merge a backup into this account. Existing days and expenses with the same id are overwritten."""
    counts = {"days": 0, "expenses": 0, "food": 0}
    for mk, m in data.items():
        if not MONTH.match(str(mk)) or not isinstance(m, dict):
            raise HTTPException(422, f"Not a backup: bad month {str(mk)[:20]!r}")
        for dk, d in (m.get("d") or {}).items():
            if not DAY.match(str(dk)) or not isinstance(d, dict):
                continue
            c, n, q = d.get("c") or {}, d.get("n") or {}, d.get("q") or {}
            for sid in SANKALP_IDS:
                if sid in c or sid in n or sid in q:
                    qty = _num(q.get(sid)) if sid in q else None
                    upsert_checkin(db, user.id, dk, sid, CheckinUpdate(done=bool(c.get(sid)), note=str(n.get(sid, ""))[:5000], qty=qty, clear_qty=qty is None))
            if isinstance(d.get("diary"), str):
                upsert_diary(db, user.id, dk, d["diary"][:100000])
            counts["days"] += 1
        for e in m.get("exp") or []:
            amt = _num(e.get("amt")) if isinstance(e, dict) else None
            if not amt or not DAY.match(str(e.get("date", ""))):
                continue
            eid = re.sub(r"[^A-Za-z0-9_-]", "", str(e.get("id") or ""))[:40] or uuid.uuid4().hex
            row = db.get(Expense, eid)
            if row is not None and row.user_id != user.id:
                eid, row = uuid.uuid4().hex, None
            if row is None:
                row = Expense(id=eid, user_id=user.id)
                db.add(row)
            row.date, row.amount = e["date"], amt
            row.category = e.get("cat") if e.get("cat") in EXPENSE_CATEGORIES else "Other"
            row.note = str(e.get("note") or "")[:500]
            counts["expenses"] += 1
        f = m.get("food") or {}
        if isinstance(f, dict) and (f.get("add") or f.get("cut")):
            upsert_food(db, user.id, mk, str(f.get("add") or "")[:300], str(f.get("cut") or "")[:300])
            counts["food"] += 1
        db.flush()
    db.commit()
    return {"restored": counts}
