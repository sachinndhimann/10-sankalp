"""Voice logging: turn a spoken or pasted note into check-ins, expenses, diary text and wisdom lines.

The browser does the speech-to-text (or the person pastes text from a dictation app). The server parses the text
into a proposal, which the person reviews; nothing is saved until /api/voice/commit.
"""
import re

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import entitlements, llm, services
from ..auth import current_user
from ..db import get_db
from ..models import User
from ..sankalps import EXPENSE_CATEGORIES, SANKALP_IDS, SANKALPS
from ..schemas import VoiceCheckin, VoiceExpense, VoiceParseIn, VoiceProposal, VoiceWisdom

router = APIRouter(prefix="/api/voice", tags=["voice"])

SYSTEM = """You turn a person's spoken or typed day-log into structured data for a habit app called Ten Sankalps.
The note may be English, Hindi, or a mix (Hinglish). Reply with ONE JSON object and nothing else:
{"checkins":[{"sankalp_id":"s4","done":true,"note":"short note","qty":12}],
 "expenses":[{"amount":250,"category":"Food","note":"lunch"}],
 "diary":"text for the diary, in the person's own words, or empty",
 "wisdom":[{"text":"a line they quote from a book","source":"book name or empty"}],
 "food_add":"food added this month, or empty","food_cut":"food cut this month, or empty"}
Sankalps: """ + "; ".join(f'{s["id"]}={s["en"]}' + (f' (qty in {s["unit"]})' if s.get("unit") else "") for s in SANKALPS) + """.
Expense categories: """ + ", ".join(EXPENSE_CATEGORIES) + """.
Rules: only include what the person actually said. Never invent amounts, pages or minutes. qty is a number (pages for s4, minutes for s7 and s8) or null.
Keep notes short, in the language spoken. Put reflections, feelings and the story of the day in "diary" (first person, lightly cleaned up, same language). Amounts are rupees unless said otherwise.
Do not add a check-in for s1 or s2 yourself: diary text and expenses mark those automatically."""


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def basic_parse(text: str, date: str) -> VoiceProposal:
    """No-API-key fallback: a few plain patterns, and everything else goes to the diary."""
    exp, checks = [], []
    for m in re.finditer(r"(?:spent|paid|gave|खर्च|₹|rs\.?|rupees?)\s*(?:rs\.?|₹)?\s*(\d[\d,]*(?:\.\d+)?)(?:\s*(?:rupees?|rs\.?|रुपये|रुपए))?(?:\s*(?:on|for|का|के लिए)\s+([^,.;\n]{1,60}))?", text, re.I):
        exp.append(VoiceExpense(amount=_num(m[1]), category="Food" if m[2] and re.search(r"food|lunch|dinner|tea|snack|खाना", m[2], re.I) else "Other", note=(m[2] or "").strip()))
    m = re.search(r"(\d+)\s*(?:pages?|पन्ने|पृष्ठ)", text, re.I)
    if m:
        checks.append(VoiceCheckin(sankalp_id="s4", qty=_num(m[1]), note="read" if not re.search(r"[ऀ-ॿ]", text) else "पढ़ा"))
    m = re.search(r"(\d+)\s*(?:minutes?|mins?|मिनट)\s*(?:of\s+)?(?:(run|running|walk|walking|cricket|football|yoga|gym|swim\w*|badminton|cycling)|(guitar|singing|painting|drawing|piano|music|riding))?", text, re.I)
    if m and (m[2] or m[3]):
        checks.append(VoiceCheckin(sankalp_id="s7" if m[2] else "s8", qty=_num(m[1]), note=(m[2] or m[3]).lower()))
    return VoiceProposal(date=date, checkins=checks, expenses=exp, diary=text.strip(), engine="basic")  # kept whole; edited in the review step


def llm_parse(user_id: int, text: str, date: str, lang: str) -> VoiceProposal | None:
    raw = llm.complete(user_id, SYSTEM, f"Date: {date}\nPreferred language: {lang}\nNote:\n{text}", max_tokens=1200)
    obj = llm.extract_json(raw)
    if obj is None:
        return None
    cks = []
    for c in obj.get("checkins") or []:
        try:
            if c.get("sankalp_id") in SANKALP_IDS and c["sankalp_id"] not in ("s1", "s2"):
                q = c.get("qty")
                cks.append(VoiceCheckin(sankalp_id=c["sankalp_id"], done=bool(c.get("done", True)), note=str(c.get("note") or "")[:1000], qty=float(q) if isinstance(q, (int, float)) and q >= 0 else None))
        except (TypeError, ValueError):
            continue
    exps = []
    for e in obj.get("expenses") or []:
        try:
            if float(e["amount"]) > 0:
                exps.append(VoiceExpense(amount=float(e["amount"]), category=e.get("category") if e.get("category") in EXPENSE_CATEGORIES else "Other", note=str(e.get("note") or "")[:500]))
        except (KeyError, TypeError, ValueError):
            continue
    wis = [VoiceWisdom(text=str(w["text"])[:1000], source=str(w.get("source") or "")[:200]) for w in obj.get("wisdom") or [] if isinstance(w, dict) and w.get("text")]
    return VoiceProposal(date=date, checkins=cks, expenses=exps[:30], diary=str(obj.get("diary") or "")[:20000], wisdom=wis[:10],
                         food_add=str(obj.get("food_add") or "")[:300], food_cut=str(obj.get("food_cut") or "")[:300], engine="llm")


@router.post("/parse", response_model=VoiceProposal)
def parse(body: VoiceParseIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """AI reading while the person's daily allowance lasts (a few a day on Free, many on Pro), simple rules after that."""
    if llm.available():
        if entitlements.ai_take(db, user, services.today_for(db, user)):
            p = llm_parse(user.id, body.text, body.date, body.lang)
            if p:
                return p
        else:
            p = basic_parse(body.text, body.date)
            p.notice = "ai_limit"
            return p
    return basic_parse(body.text, body.date)


@router.post("/commit")
def commit(body: VoiceProposal, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Save a proposal (as edited by the person). Notes are appended to what is already there, never overwritten."""
    saved = {"checkins": 0, "expenses": 0, "diary": False, "wisdom": 0}
    for c in body.checkins:
        if c.sankalp_id not in SANKALP_IDS:
            continue
        from ..models import Checkin
        from sqlalchemy import select
        old = db.scalar(select(Checkin).where(Checkin.user_id == user.id, Checkin.date == body.date, Checkin.sankalp_id == c.sankalp_id))
        note = c.note
        if note and old and old.note and note not in old.note:
            note = old.note + "; " + note
        elif not note and old:
            note = old.note
        services.set_checkin(db, user.id, body.date, c.sankalp_id, done=c.done, note=note, qty=c.qty)
        saved["checkins"] += 1
    for e in body.expenses:
        services.add_expense(db, user.id, body.date, e.amount, e.category, e.note)
        saved["expenses"] += 1
    if body.diary.strip():
        services.write_diary(db, user.id, body.date, body.diary.strip(), "append")
        saved["diary"] = True
    for w in body.wisdom:
        services.add_wisdom(db, user.id, body.date, w.text, w.source)
        saved["wisdom"] += 1
    if body.food_add.strip() or body.food_cut.strip():
        services.merge_food(db, user.id, body.date[:7], body.food_add.strip(), body.food_cut.strip())
        services.set_checkin(db, user.id, body.date, "s5", done=True)
    db.commit()
    return {"saved": saved}
