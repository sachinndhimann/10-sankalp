"""Logic shared by the web API, the voice parser and the MCP server."""
import hashlib
from datetime import date as Date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import Checkin, DiaryEntry, Expense, FoodPlan, Shield, User, UserPref, WisdomLine
from .sankalps import EXPENSE_CATEGORIES, SANKALP_IDS, SANKALPS
from .schemas import CheckinUpdate
from .routers.days import upsert_checkin, upsert_diary
from .routers.expenses import upsert_food
import uuid


def get_pref(db: Session, user_id: int) -> UserPref:
    p = db.get(UserPref, user_id)
    if p is None:
        p = UserPref(user_id=user_id, tz="UTC", reminder_enabled=False, reminder_time="21:00", season_theme="classic")
        db.add(p)
        db.commit()
    return p


def today_for(db: Session, user: User) -> str:
    tz = get_pref(db, user.id).tz or "UTC"
    try:
        return datetime.now(ZoneInfo(tz)).date().isoformat()
    except Exception:
        return datetime.now(timezone.utc).date().isoformat()


def iso_week(d: str) -> str:
    y, w, _ = Date.fromisoformat(d).isocalendar()
    return f"{y}-W{w:02d}"


# ---- writes -------------------------------------------------------------------------------------------------------

def set_checkin(db: Session, user_id: int, date: str, sid: str, done: bool | None = None, note: str | None = None, qty: float | None = None):
    row = upsert_checkin(db, user_id, date, sid, CheckinUpdate(done=done, note=note, qty=qty))
    return row


def add_expense(db: Session, user_id: int, date: str, amount: float, category: str = "Other", note: str = "") -> Expense:
    e = Expense(id=uuid.uuid4().hex, user_id=user_id, date=date, amount=amount, category=category if category in EXPENSE_CATEGORIES else "Other", note=note[:500])
    db.add(e)
    upsert_checkin(db, user_id, date, "s2", CheckinUpdate(done=True))
    return e


def write_diary(db: Session, user_id: int, date: str, text: str, mode: str = "append") -> DiaryEntry:
    row = db.scalar(select(DiaryEntry).where(DiaryEntry.user_id == user_id, DiaryEntry.date == date))
    if mode == "append" and row is not None and row.text.strip():
        text = row.text.rstrip() + "\n\n" + text
    entry = upsert_diary(db, user_id, date, text)
    upsert_checkin(db, user_id, date, "s1", CheckinUpdate(done=True))
    return entry


def add_wisdom(db: Session, user_id: int, date: str, text: str, source: str = "") -> WisdomLine:
    w = WisdomLine(user_id=user_id, date=date, text=text.strip()[:1000], source=source.strip()[:200])
    db.add(w)
    upsert_checkin(db, user_id, date, "s4", CheckinUpdate(done=True))
    return w


def merge_food(db: Session, user_id: int, month: str, add: str, cut: str) -> None:
    row = db.scalar(select(FoodPlan).where(FoodPlan.user_id == user_id, FoodPlan.month == month))
    a, c = (row.add if row else ""), (row.cut if row else "")
    join = lambda old, new: old if not new or new.lower() in old.lower() else (f"{old}, {new}" if old else new)
    upsert_food(db, user_id, month, join(a, add)[:300], join(c, cut)[:300])


# ---- reads --------------------------------------------------------------------------------------------------------

def day_view(db: Session, user_id: int, date: str) -> dict:
    cks = {r.sankalp_id: {"done": r.done, "note": r.note, "qty": r.qty} for r in db.scalars(select(Checkin).where(Checkin.user_id == user_id, Checkin.date == date))}
    diary = db.scalar(select(DiaryEntry.text).where(DiaryEntry.user_id == user_id, DiaryEntry.date == date)) or ""
    spent = db.scalar(select(func.coalesce(func.sum(Expense.amount), 0)).where(Expense.user_id == user_id, Expense.date == date))
    return {
        "date": date,
        "sankalps": [{"id": s["id"], "title": s["en"], **{"done": False, "note": "", "qty": None}, **cks.get(s["id"], {})} for s in SANKALPS],
        "kept": sum(1 for v in cks.values() if v["done"]),
        "of": len(SANKALPS),
        "diary": diary,
        "spent": round(float(spent), 2),
    }


def shield_dates(db: Session, user_id: int) -> set[str]:
    return set(db.scalars(select(Shield.date).where(Shield.user_id == user_id)))


def done_dates(db: Session, user_id: int, end: str) -> set[str]:
    rows = db.scalars(select(Checkin.date).where(Checkin.user_id == user_id, Checkin.done.is_(True), Checkin.date <= end)).all()
    return set(rows) | shield_dates(db, user_id)


def streak_ending(days: set[str], end: Date) -> int:
    d = end if end.isoformat() in days else end - timedelta(days=1)
    n = 0
    while d.isoformat() in days:
        n += 1
        d -= timedelta(days=1)
    return n


def window_stats(db: Session, user_id: int, start: str, end: str) -> dict:
    rows = db.scalars(select(Checkin).where(Checkin.user_id == user_id, Checkin.date >= start, Checkin.date <= end)).all()
    kept = {s["id"]: 0 for s in SANKALPS}
    active: set[str] = set()
    pages = minutes = 0.0
    notes = []
    for r in sorted(rows, key=lambda r: r.date):
        if r.done:
            kept[r.sankalp_id] = kept.get(r.sankalp_id, 0) + 1
            active.add(r.date)
        if r.sankalp_id == "s4" and r.qty:
            pages += r.qty
        if r.sankalp_id in ("s7", "s8") and r.qty:
            minutes += r.qty
        if r.note:
            notes.append({"date": r.date, "sankalp_id": r.sankalp_id, "note": r.note[:200]})
    diary = [{"date": e.date, "text": e.text[:400]} for e in db.scalars(select(DiaryEntry).where(DiaryEntry.user_id == user_id, DiaryEntry.date >= start, DiaryEntry.date <= end, DiaryEntry.text != "").order_by(DiaryEntry.date))]
    exp = db.execute(select(Expense.category, func.sum(Expense.amount)).where(Expense.user_id == user_id, Expense.date >= start, Expense.date <= end).group_by(Expense.category)).all()
    by_cat = {c: round(float(v), 2) for c, v in exp}
    days = (Date.fromisoformat(end) - Date.fromisoformat(start)).days + 1
    return {
        "start": start, "end": end, "days": days,
        "kept_by_sankalp": kept, "kept_total": sum(kept.values()), "possible": days * len(SANKALPS),
        "active_days": len(active), "pages_read": pages, "practice_minutes": minutes,
        "notes": notes[-40:], "diary": diary[-14:], "spent": round(sum(by_cat.values()), 2), "spent_by_category": by_cat,
        "wisdom": [w.text for w in db.scalars(select(WisdomLine).where(WisdomLine.user_id == user_id, WisdomLine.date >= start, WisdomLine.date <= end).order_by(WisdomLine.date).limit(10))],
    }


def month_bounds(month: str) -> tuple[str, str]:
    y, m = int(month[:4]), int(month[5:])
    first = Date(y, m, 1)
    last = (Date(y + (m == 12), m % 12 + 1, 1)) - timedelta(days=1)
    return first.isoformat(), last.isoformat()


def prev_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:])
    return f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}"


def recap(db: Session, user_id: int, month: str) -> dict:
    start, end = month_bounds(month)
    st = window_stats(db, user_id, start, end)
    food = lambda mo: (lambda r: {"add": r.add if r else "", "cut": r.cut if r else ""})(db.scalar(select(FoodPlan).where(FoodPlan.user_id == user_id, FoodPlan.month == mo)))
    note_for = lambda sid: [n for n in st["notes"] if n["sankalp_id"] == sid]
    return {
        "month": month,
        "kept_percent": round(100 * st["kept_total"] / st["possible"]) if st["possible"] else 0,
        "active_days": st["active_days"], "days": st["days"],
        "kept_by_sankalp": st["kept_by_sankalp"],
        "food": {**food(month), "previous": food(prev_month(month)), "previous_month": prev_month(month)},
        "travel": {"days": st["kept_by_sankalp"]["s3"], "spent": st["spent_by_category"].get("Travel", 0.0), "notes": note_for("s3")},
        "giving": {"days": st["kept_by_sankalp"]["s10"], "spent": st["spent_by_category"].get("Giving", 0.0), "notes": note_for("s10")},
        "nature_days": st["kept_by_sankalp"]["s9"],
        "pages_read": st["pages_read"], "practice_minutes": st["practice_minutes"],
        "spent": st["spent"], "spent_by_category": st["spent_by_category"],
        "diary_days": len(st["diary"]) if len(st["diary"]) < 14 else int(db.scalar(select(func.count()).select_from(DiaryEntry).where(DiaryEntry.user_id == user_id, DiaryEntry.date >= start, DiaryEntry.date <= end, DiaryEntry.text != "")) or 0),
    }


def year_review(db: Session, user_id: int, year: int) -> dict:
    start, end = f"{year}-01-01", f"{year}-12-31"
    st = window_stats(db, user_id, start, end)
    rows = db.execute(select(Checkin.date).where(Checkin.user_id == user_id, Checkin.done.is_(True), Checkin.date >= start, Checkin.date <= end)).all()
    days = sorted({r[0] for r in rows} | {d for d in shield_dates(db, user_id) if d.startswith(str(year))})
    best = run = 0
    prev = None
    for d in days:
        run = run + 1 if prev and (Date.fromisoformat(d) - Date.fromisoformat(prev)).days == 1 else 1
        best, prev = max(best, run), d
    per_month = [0] * 12
    for (d,) in rows:
        per_month[int(d[5:7]) - 1] += 1
    top = max(st["kept_by_sankalp"], key=lambda k: st["kept_by_sankalp"][k])
    return {
        "year": year, "kept_total": st["kept_total"], "active_days": len(days), "best_streak": best,
        "kept_by_sankalp": st["kept_by_sankalp"], "top_sankalp": top if st["kept_total"] else None,
        "per_month": per_month, "pages_read": st["pages_read"], "practice_minutes": st["practice_minutes"],
        "spent": st["spent"], "diary_days": int(db.scalar(select(func.count()).select_from(DiaryEntry).where(DiaryEntry.user_id == user_id, DiaryEntry.date >= start, DiaryEntry.date <= end, DiaryEntry.text != "")) or 0),
        "wisdom_lines": int(db.scalar(select(func.count()).select_from(WisdomLine).where(WisdomLine.user_id == user_id, WisdomLine.date >= start, WisdomLine.date <= end)) or 0),
    }


SEED_WISDOM = [
    ("You have a right to your actions, but never to their fruits.", "Bhagavad Gita 2.47"),
    ("Hatred is never ended by hatred, but by love. This is an eternal law.", "Dhammapada 5"),
    ("बुरा जो देखन मैं चला, बुरा न मिलिया कोय। जो दिल खोजा आपना, मुझसे बुरा न कोय॥", "Kabir"),
    ("The mind is restless, but it can be trained by practice and letting go.", "Bhagavad Gita 6.35"),
    ("काल करे सो आज कर, आज करे सो अब। पल में परलय होएगी, बहुरि करेगा कब॥", "Kabir"),
    ("Drop by drop is the water pot filled.", "Dhammapada 9"),
    ("Let a person lift themselves by their own self; let them not lower themselves.", "Bhagavad Gita 6.5"),
    ("Better than a thousand hollow words is one word that brings peace.", "Dhammapada 8"),
]


def daily_wisdom(db: Session, user_id: int, date: str) -> dict:
    """One line for the day: from the user's own journal when they have one, otherwise a classic."""
    mine = db.scalars(select(WisdomLine).where(WisdomLine.user_id == user_id).order_by(WisdomLine.id)).all()
    h = int(hashlib.sha256(f"{user_id}:{date}".encode()).hexdigest(), 16)
    if mine:
        w = mine[h % len(mine)]
        return {"text": w.text, "source": w.source, "date": w.date, "mine": True}
    t, s = SEED_WISDOM[int(hashlib.sha256(date.encode()).hexdigest(), 16) % len(SEED_WISDOM)]
    return {"text": t, "source": s, "date": None, "mine": False}
