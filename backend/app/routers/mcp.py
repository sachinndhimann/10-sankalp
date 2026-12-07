"""A Model Context Protocol server, so Claude and other AI tools can work with your sankalps.

Stateless "streamable HTTP" transport: JSON-RPC 2.0 over POST /api/mcp, authenticated with a personal access token
(`Authorization: Bearer sk_sankalp_...`) created in the app under More > AI tools.
"""
import json
from datetime import date as Date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth, entitlements, services
from ..db import get_db
from ..models import Expense, User, WisdomLine
from ..sankalps import EXPENSE_CATEGORIES, SANKALP_IDS, SANKALPS
from .progress import progress as progress_endpoint

router = APIRouter(prefix="/api", tags=["mcp"])
PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"]

DATE = {"type": "string", "description": "YYYY-MM-DD. Defaults to today in the person's time zone."}
TOOLS = [
    {"name": "get_today", "description": "The ten sankalps for a day: which are kept, notes, amounts (pages/minutes), diary text and money spent.",
     "inputSchema": {"type": "object", "properties": {"date": DATE}}},
    {"name": "get_progress", "description": "Progress over the last N days: percent kept, current and best streaks per sankalp, shields used.",
     "inputSchema": {"type": "object", "properties": {"days": {"type": "integer", "minimum": 1, "maximum": 366, "default": 30}, "end": DATE}}},
    {"name": "get_summary", "description": "Raw material for a reflection: what was kept, notes, diary excerpts, spending and wisdom lines for the last week or a calendar month.",
     "inputSchema": {"type": "object", "properties": {"period": {"type": "string", "enum": ["week", "month"], "default": "week"}, "end": DATE}}},
    {"name": "get_monthly_recap", "description": "Monthly recap: food added/cut, travel and giving tallies, pages read, spending.",
     "inputSchema": {"type": "object", "properties": {"month": {"type": "string", "description": "YYYY-MM"}}, "required": ["month"]}},
    {"name": "log_checkin", "description": "Mark a sankalp kept (or not) for a day, optionally with a short note and a number (pages for s4, minutes for s7/s8). Sankalps: " + "; ".join(f'{s["id"]}={s["en"]}' for s in SANKALPS),
     "inputSchema": {"type": "object", "properties": {"sankalp_id": {"type": "string", "enum": SANKALP_IDS}, "done": {"type": "boolean", "default": True}, "note": {"type": "string"}, "qty": {"type": "number", "minimum": 0}, "date": DATE}, "required": ["sankalp_id"]}},
    {"name": "add_expense", "description": "Write down an expense (also marks sankalp 2 kept for that day). Amounts are in rupees.",
     "inputSchema": {"type": "object", "properties": {"amount": {"type": "number", "exclusiveMinimum": 0}, "category": {"type": "string", "enum": EXPENSE_CATEGORIES}, "note": {"type": "string"}, "date": DATE}, "required": ["amount"]}},
    {"name": "list_expenses", "description": "A month's expenses with total and per-category breakdown.",
     "inputSchema": {"type": "object", "properties": {"month": {"type": "string", "description": "YYYY-MM"}}, "required": ["month"]}},
    {"name": "write_diary", "description": "Add to a day's diary (appends by default; also marks sankalp 1 kept).",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "mode": {"type": "string", "enum": ["append", "replace"], "default": "append"}, "date": DATE}, "required": ["text"]}},
    {"name": "add_wisdom", "description": "Save a line from a book to the wisdom journal (also marks sankalp 4 kept).",
     "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}, "source": {"type": "string"}, "date": DATE}, "required": ["text"]}},
    {"name": "list_wisdom", "description": "The most recent lines in the wisdom journal.",
     "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20}}}},
]


class ToolError(Exception):
    pass


def _date(args: dict, db: Session, user: User) -> str:
    d = args.get("date") or services.today_for(db, user)
    try:
        Date.fromisoformat(d)
    except (TypeError, ValueError) as exc:
        raise ToolError("date must be YYYY-MM-DD") from exc
    return d


def _month(args: dict) -> str:
    m = str(args.get("month", ""))
    if len(m) != 7 or m[4] != "-" or not (m[:4] + m[5:]).isdigit() or not 1 <= int(m[5:]) <= 12:
        raise ToolError("month must be YYYY-MM")
    return m


def call_tool(name: str, a: dict, db: Session, user: User):
    if name == "get_today":
        return services.day_view(db, user.id, _date(a, db, user))
    if name == "get_progress":
        end = _date({"date": a.get("end")}, db, user)
        return progress_endpoint(end=end, days=int(a.get("days", 30)), user=user, db=db)
    if name == "get_summary":
        end = _date({"date": a.get("end")}, db, user)
        if a.get("period", "week") == "month":
            start, stop = services.month_bounds(end[:7])
            return services.window_stats(db, user.id, start, min(stop, end))
        return services.window_stats(db, user.id, (Date.fromisoformat(end) - timedelta(days=6)).isoformat(), end)
    if name == "get_monthly_recap":
        return services.recap(db, user.id, _month(a))
    if name == "log_checkin":
        if a.get("sankalp_id") not in SANKALP_IDS:
            raise ToolError("unknown sankalp_id")
        d = _date(a, db, user)
        qty = a.get("qty")
        row = services.set_checkin(db, user.id, d, a["sankalp_id"], done=bool(a.get("done", True)), note=a.get("note"), qty=float(qty) if qty is not None else None)
        db.commit()
        return {"date": d, "sankalp_id": row.sankalp_id, "done": row.done, "note": row.note, "qty": row.qty}
    if name == "add_expense":
        try:
            amount = float(a["amount"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ToolError("amount must be a number") from exc
        if not 0 < amount <= 1e9:
            raise ToolError("amount must be positive")
        e = services.add_expense(db, user.id, _date(a, db, user), amount, a.get("category", "Other"), str(a.get("note", "")))
        db.commit()
        return {"id": e.id, "date": e.date, "amount": e.amount, "category": e.category, "note": e.note}
    if name == "list_expenses":
        m = _month(a)
        rows = db.scalars(select(Expense).where(Expense.user_id == user.id, Expense.date.startswith(m)).order_by(Expense.date.desc())).all()
        by: dict[str, float] = {}
        for e in rows:
            by[e.category] = round(by.get(e.category, 0) + e.amount, 2)
        return {"month": m, "total": round(sum(e.amount for e in rows), 2), "by_category": by, "items": [{"id": e.id, "date": e.date, "amount": e.amount, "category": e.category, "note": e.note} for e in rows]}
    if name == "write_diary":
        text = str(a.get("text", "")).strip()
        if not text:
            raise ToolError("text is empty")
        d = _date(a, db, user)
        entry = services.write_diary(db, user.id, d, text[:20000], "replace" if a.get("mode") == "replace" else "append")
        db.commit()
        return {"date": d, "text": entry.text}
    if name == "add_wisdom":
        text = str(a.get("text", "")).strip()
        if not text:
            raise ToolError("text is empty")
        w = services.add_wisdom(db, user.id, _date(a, db, user), text, str(a.get("source", "")))
        db.commit()
        return {"id": w.id, "date": w.date, "text": w.text, "source": w.source}
    if name == "list_wisdom":
        rows = db.scalars(select(WisdomLine).where(WisdomLine.user_id == user.id).order_by(WisdomLine.date.desc(), WisdomLine.id.desc()).limit(min(int(a.get("limit", 20)), 100)))
        return [{"id": w.id, "date": w.date, "text": w.text, "source": w.source} for w in rows]
    raise ToolError(f"unknown tool {name}")


def handle(msg: dict, db: Session, user: User) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or "method" not in msg:
        return {"jsonrpc": "2.0", "id": msg.get("id") if isinstance(msg, dict) else None, "error": {"code": -32600, "message": "Invalid request"}}
    mid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:
        return None  # a notification (e.g. notifications/initialized) gets no reply
    ok = lambda result: {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "initialize":
        want = params.get("protocolVersion")
        return ok({"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0], "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "ten-sankalps", "version": "1.0.0"},
                   "instructions": "Tools for the person's Ten Sankalps practice: read progress and summaries, log check-ins, expenses, diary and wisdom lines. Writes change real data, so confirm with the person before logging anything they did not say."})
    if method == "ping":
        return ok({})
    if method == "tools/list":
        return ok({"tools": TOOLS})
    if method == "tools/call":
        try:
            result = call_tool(params.get("name", ""), params.get("arguments") or {}, db, user)
            return ok({"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}], "isError": False})
        except ToolError as exc:
            db.rollback()
            return ok({"content": [{"type": "text", "text": str(exc)}], "isError": True})
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def mcp_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Like token_user, but a 401 tells OAuth-capable clients where to start (RFC 9728)."""
    try:
        user = auth.token_user(request, db)
        if not entitlements.has_pro(db, user):
            raise HTTPException(402, "AI tools need Ten Sankalps Pro. Upgrade in the app, then try again.")
        return user
    except HTTPException as exc:
        if exc.status_code == 402:
            raise
        from .oauth import base_url
        exc.headers = {"WWW-Authenticate": f'Bearer resource_metadata="{base_url(request)}/.well-known/oauth-protected-resource"'}
        raise


@router.post("/mcp")
async def mcp(request: Request, user: User = Depends(mcp_user), db: Session = Depends(get_db)):
    try:
        payload = await request.json()
    except ValueError:
        return Response(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}), media_type="application/json", status_code=400)
    if isinstance(payload, list):
        out = [r for r in (handle(m, db, user) for m in payload) if r is not None]
        return Response(json.dumps(out), media_type="application/json") if out else Response(status_code=202)
    res = handle(payload, db, user)
    return Response(json.dumps(res), media_type="application/json") if res is not None else Response(status_code=202)


@router.get("/mcp")
def mcp_get():
    return Response(status_code=405, headers={"Allow": "POST"})
