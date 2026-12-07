"""Reflections, monthly recap, year in review, wisdom journal, streak shield, preferences and API tokens."""
from datetime import date as Date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, entitlements, llm, services
from ..db import get_db
from ..models import ApiToken, Checkin, Reflection, Shield, User, WisdomLine
from ..sankalps import SANKALPS
from ..schemas import DateStr, MonthStr, PrefsIn, ShieldIn, TokenIn, WisdomIn

router = APIRouter(prefix="/api", tags=["insights"])
NAMES = {s["id"]: s["en"] for s in SANKALPS}


# ---- reflections --------------------------------------------------------------------------------------------------

REFLECT_SYSTEM = """You are a warm, honest companion for a person's daily practice of ten sankalps (resolutions).
Write a short reflection (110 to 160 words) on their {period}, in {language}. Speak to them as "you".
Name what went well with specifics, notice one gentle pattern (for example a sankalp they keep skipping, or a good run), and end with one small, concrete suggestion for the next {period}.
No bullet points, no headings, no flattery, no guilt. Use only the data given; never invent events."""


def basic_reflection(st: dict, lang: str, period: str) -> str:
    best = max(st["kept_by_sankalp"], key=lambda k: st["kept_by_sankalp"][k])
    worst = min(st["kept_by_sankalp"], key=lambda k: st["kept_by_sankalp"][k])
    pct = round(100 * st["kept_total"] / st["possible"]) if st["possible"] else 0
    if lang == "hi":
        return (f"इस {'सप्ताह' if period == 'week' else 'माह'} आपने {st['days']} में से {st['active_days']} दिन कम से कम एक संकल्प निभाया, कुल {pct}% संकल्प पूरे हुए। "
                f"सबसे नियमित रहा: {SANKALPS[int(best[1:]) - 1]['hi']}। सबसे कम ध्यान मिला: {SANKALPS[int(worst[1:]) - 1]['hi']}। अगली बार उसी एक संकल्प को छोटे रूप में, बस दो मिनट, निभाकर देखें।")
    pages = f" You read about {int(st['pages_read'])} pages." if st["pages_read"] else ""
    return (f"This {period} you kept at least one sankalp on {st['active_days']} of {st['days']} days, and {pct}% of all possible check-ins are done.{pages} "
            f"Your steadiest one was \"{NAMES[best]}\" ({st['kept_by_sankalp'][best]} days). The one that got the least attention was \"{NAMES[worst]}\" ({st['kept_by_sankalp'][worst]} days). "
            f"For the next {period}, try the smallest possible version of that one: two minutes counts.")


@router.get("/reflection")
def reflection(period: str = Query("week", pattern="^(week|month)$"), end: DateStr | None = None, lang: str = Query("en", pattern="^(en|hi)$"),
               refresh: bool = False, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    """An AI reflection on the last 7 days (ending `end`) or on a calendar month (`end` is any date in it). Saved after the first call."""
    end = end or services.today_for(db, user)
    if period == "week":
        start, key = (Date.fromisoformat(end) - timedelta(days=6)).isoformat(), end
    else:
        start, stop = services.month_bounds(end[:7])
        end, key = min(stop, end), end[:7]
    saved = db.scalar(select(Reflection).where(Reflection.user_id == user.id, Reflection.kind == period, Reflection.key == key, Reflection.lang == lang))
    if saved and not refresh:
        return {"period": period, "start": start, "end": end, "text": saved.text, "engine": saved.engine, "saved": True, "ai_locked": saved.engine == "basic" and llm.available() and not entitlements.has_pro(db, user)}
    st = services.window_stats(db, user.id, start, end)
    text, ai_locked = None, False
    if llm.available() and not entitlements.has_pro(db, user):
        ai_locked = True  # Free gets the built-in summary; the AI reflection is a Pro feature
    elif (st["kept_total"] or st["diary"]) and llm.available() and entitlements.ai_take(db, user, services.today_for(db, user)):
        text = llm.complete(user.id, REFLECT_SYSTEM.format(period=period, language="Hindi" if lang == "hi" else "English"), str({k: v for k, v in st.items() if k != "possible"}), max_tokens=500)
    eng = "llm" if text else "basic"
    text = text or basic_reflection(st, lang, period)
    if saved:
        saved.text, saved.engine = text, eng
    else:
        db.add(Reflection(user_id=user.id, kind=period, key=key, lang=lang, text=text, engine=eng))
    db.commit()
    return {"period": period, "start": start, "end": end, "text": text, "engine": eng, "saved": False, "ai_locked": ai_locked}


@router.get("/recap/{month}")
def recap(month: MonthStr, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    return services.recap(db, user.id, month)


@router.get("/year/{year}")
def year(year: int, user: User = Depends(entitlements.require_pro("year_card")), db: Session = Depends(get_db)):
    if not 2000 <= year <= 2200:
        raise HTTPException(422, "Bad year")
    return services.year_review(db, user.id, year)


# ---- wisdom journal -----------------------------------------------------------------------------------------------

def _w(w: WisdomLine) -> dict:
    return {"id": w.id, "date": w.date, "text": w.text, "source": w.source}


@router.get("/wisdom")
def list_wisdom(user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    return [_w(w) for w in db.scalars(select(WisdomLine).where(WisdomLine.user_id == user.id).order_by(WisdomLine.date.desc(), WisdomLine.id.desc()).limit(500))]


@router.get("/wisdom/daily")
def wisdom_daily(date: DateStr | None = None, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    return services.daily_wisdom(db, user.id, date or services.today_for(db, user))


@router.post("/wisdom", status_code=201)
def add_wisdom(body: WisdomIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    w = services.add_wisdom(db, user.id, body.date or services.today_for(db, user), body.text, body.source)
    db.commit()
    return _w(w)


@router.delete("/wisdom/{wid}", status_code=204)
def delete_wisdom(wid: int, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    w = db.get(WisdomLine, wid)
    if w is None or w.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(w)
    db.commit()
    return Response(status_code=204)


# ---- streak shield ------------------------------------------------------------------------------------------------

@router.get("/shield")
def shield_status(user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    today = services.today_for(db, user)
    used = db.scalar(select(Shield).where(Shield.user_id == user.id, Shield.week == services.iso_week(today)))
    return {"week": services.iso_week(today), "available": used is None, "used_on": used.date if used else None}


@router.post("/shield")
def use_shield(body: ShieldIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    """Cover one missed day so it doesn't break your streak. One per week; only recent days; only days with nothing kept."""
    today = services.today_for(db, user)
    d = Date.fromisoformat(body.date)
    if d >= Date.fromisoformat(today) or (Date.fromisoformat(today) - d).days > 7:
        raise HTTPException(400, "A shield can cover a missed day from the last 7 days, not today")
    week = services.iso_week(body.date)
    if db.scalar(select(Shield).where(Shield.user_id == user.id, Shield.week == week)):
        raise HTTPException(409, "This week's shield is already used")
    if db.scalar(select(Checkin.id).where(Checkin.user_id == user.id, Checkin.date == body.date, Checkin.done.is_(True)).limit(1)):
        raise HTTPException(400, "That day already counts")
    db.add(Shield(user_id=user.id, date=body.date, week=week))
    db.commit()
    return {"ok": True, "date": body.date, "week": week}


# ---- preferences --------------------------------------------------------------------------------------------------

def _prefs(p) -> dict:
    return {"tz": p.tz, "reminder_enabled": p.reminder_enabled, "reminder_time": p.reminder_time, "season_theme": p.season_theme, "ai": llm.available()}


@router.get("/prefs")
def get_prefs(user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    return _prefs(services.get_pref(db, user.id))


@router.put("/prefs")
def put_prefs(body: PrefsIn, user: User = Depends(auth.current_user), db: Session = Depends(get_db)):
    p = services.get_pref(db, user.id)
    if body.tz is not None:
        from zoneinfo import ZoneInfo
        try:
            ZoneInfo(body.tz)
        except Exception as exc:
            raise HTTPException(422, "Unknown time zone") from exc
        p.tz = body.tz
    for f in ("reminder_enabled", "reminder_time", "season_theme"):
        if getattr(body, f) is not None:
            setattr(p, f, getattr(body, f))
    db.commit()
    return _prefs(p)


# ---- API tokens (for MCP and other tools) -------------------------------------------------------------------------

@router.get("/tokens")
def list_tokens(user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    return [{"id": t.id, "name": t.name, "prefix": t.prefix, "created_at": t.created_at, "last_used_at": t.last_used_at}
            for t in db.scalars(select(ApiToken).where(ApiToken.user_id == user.id).order_by(ApiToken.id.desc()))]


@router.post("/tokens", status_code=201)
def create_token(body: TokenIn, user: User = Depends(entitlements.require_pro("ai_tools", cookie_only=True)), db: Session = Depends(get_db)):
    """Create a personal access token. The full token is returned once and never stored."""
    if len(db.scalars(select(ApiToken.id).where(ApiToken.user_id == user.id)).all()) >= 10:
        raise HTTPException(400, "Up to 10 tokens. Delete one first.")
    token = auth.new_token()
    row = ApiToken(user_id=user.id, name=body.name.strip() or "AI tool", prefix=token[:16], token_hash=auth.hash_token(token))
    db.add(row)
    db.commit()
    return {"id": row.id, "name": row.name, "token": token}


@router.delete("/tokens/{tid}", status_code=204)
def delete_token(tid: int, user: User = Depends(auth.cookie_user), db: Session = Depends(get_db)):
    t = db.get(ApiToken, tid)
    if t is None or t.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(t)
    db.commit()
    return Response(status_code=204)
