from datetime import date as Date, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user
from ..db import get_db
from ..models import Checkin, Shield, User
from ..sankalps import SANKALP_IDS, SANKALPS
from ..schemas import DateStr

router = APIRouter(prefix="/api", tags=["progress"])


def streak_ending(done_dates: set[str], end: Date) -> int:
    """Consecutive kept days ending at `end`, or at the day before if `end` isn't kept yet."""
    d = end if end.isoformat() in done_dates else end - timedelta(days=1)
    n = 0
    while d.isoformat() in done_dates:
        n += 1
        d -= timedelta(days=1)
    return n


@router.get("/progress")
def progress(end: DateStr = Query(), days: int = Query(30, ge=1, le=366), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Per-sankalp kept days, current and best streak over the window, plus overall completion."""
    end_d = Date.fromisoformat(end)
    window = [(end_d - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    rows = db.execute(select(Checkin.sankalp_id, Checkin.date).where(Checkin.user_id == user.id, Checkin.done.is_(True), Checkin.date <= end)).all()
    by_s: dict[str, set[str]] = {sid: set() for sid in SANKALP_IDS}
    any_day: set[str] = set()
    for sid, d in rows:
        if sid in by_s:
            by_s[sid].add(d)
            any_day.add(d)
    shields = set(db.scalars(select(Shield.date).where(Shield.user_id == user.id)))
    out, total = [], 0
    for s in SANKALPS:
        done = by_s[s["id"]]
        kept = [d in done for d in window]
        best = run = 0
        for k in kept:
            run = run + 1 if k else 0
            best = max(best, run)
        total += sum(kept)
        out.append({"id": s["id"], "kept_days": sum(kept), "current_streak": streak_ending(done, end_d), "best_streak": best, "days": kept})
    return {
        "start": window[0],
        "end": end,
        "percent_kept": round(100 * total / (days * len(SANKALPS))),
        "any_streak": streak_ending(any_day | shields, end_d),
        "shields": sorted(d for d in shields if d >= window[0]),
        "kept_today": sum(1 for s in out if s["days"][-1]),
        "sankalps": out,
    }


@router.get("/notes")
def notes(sankalp: str | None = None, limit: int = Query(300, ge=1, le=1000), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Notes and amounts logged under each sankalp, newest first."""
    q = select(Checkin).where(Checkin.user_id == user.id, (Checkin.note != "") | Checkin.qty.is_not(None))
    if sankalp:
        q = q.where(Checkin.sankalp_id == sankalp)
    rows = db.scalars(q.order_by(Checkin.date.desc()).limit(limit))
    return [{"date": r.date, "sankalp_id": r.sankalp_id, "note": r.note, "qty": r.qty} for r in rows]
