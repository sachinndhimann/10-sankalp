"""Export everything as one CSV (Pro). The raw JSON backup at /api/backup stays free: people's own data is never locked."""
import csv
import io

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import entitlements
from ..db import get_db
from ..models import Checkin, DiaryEntry, Expense, User, WisdomLine
from ..sankalps import SANKALPS

router = APIRouter(prefix="/api", tags=["export"])
NAMES = {s["id"]: s["en"] for s in SANKALPS}


@router.get("/export.csv")
def export_csv(user: User = Depends(entitlements.require_pro("export")), db: Session = Depends(get_db)):
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["type", "date", "item", "done", "amount", "category", "note"])
    for r in db.scalars(select(Checkin).where(Checkin.user_id == user.id).order_by(Checkin.date, Checkin.sankalp_id)):
        w.writerow(["checkin", r.date, NAMES.get(r.sankalp_id, r.sankalp_id), int(r.done), "" if r.qty is None else r.qty, "", r.note])
    for e in db.scalars(select(Expense).where(Expense.user_id == user.id).order_by(Expense.date)):
        w.writerow(["expense", e.date, "", "", e.amount, e.category, e.note])
    for d in db.scalars(select(DiaryEntry).where(DiaryEntry.user_id == user.id).order_by(DiaryEntry.date)):
        w.writerow(["diary", d.date, "", "", "", "", d.text])
    for x in db.scalars(select(WisdomLine).where(WisdomLine.user_id == user.id).order_by(WisdomLine.date)):
        w.writerow(["wisdom", x.date, x.source, "", "", "", x.text])
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": 'attachment; filename="ten-sankalps-export.csv"'})
