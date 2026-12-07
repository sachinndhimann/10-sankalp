import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import current_user
from ..db import get_db
from ..models import Expense, FoodPlan, User
from ..schemas import ExpenseIn, ExpenseOut, FoodPlanIn, FoodPlanOut, MonthStr

router = APIRouter(prefix="/api", tags=["expenses"])


def _out(e: Expense) -> ExpenseOut:
    return ExpenseOut(id=e.id, date=e.date, amount=e.amount, category=e.category, note=e.note)


@router.get("/expenses")
def list_expenses(month: MonthStr = Query(), user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A month's expenses, newest first, with the total and a per-category breakdown."""
    rows = list(db.scalars(select(Expense).where(Expense.user_id == user.id, Expense.date.startswith(month)).order_by(Expense.date.desc(), Expense.created_at.desc())))
    by_cat: dict[str, float] = {}
    for e in rows:
        by_cat[e.category] = by_cat.get(e.category, 0) + e.amount
    return {"month": month, "total": round(sum(e.amount for e in rows), 2), "by_category": by_cat, "items": [_out(e) for e in rows]}


@router.post("/expenses", response_model=ExpenseOut, status_code=201)
def add_expense(body: ExpenseIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    eid = body.id or uuid.uuid4().hex
    existing = db.get(Expense, eid)
    if existing is not None:
        if existing.user_id != user.id:
            raise HTTPException(409, "Id already used")
        return _out(existing)  # a retried create is harmless
    e = Expense(id=eid, user_id=user.id, date=body.date, amount=body.amount, category=body.clean_category(), note=body.note)
    db.add(e)
    db.commit()
    return _out(e)


@router.delete("/expenses/{expense_id}", status_code=204)
def delete_expense(expense_id: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    e = db.get(Expense, expense_id)
    if e is None or e.user_id != user.id:
        raise HTTPException(404, "Not found")
    db.delete(e)
    db.commit()
    return Response(status_code=204)


@router.get("/food/{month}", response_model=FoodPlanOut)
def get_food(month: MonthStr, user: User = Depends(current_user), db: Session = Depends(get_db)):
    row = db.scalar(select(FoodPlan).where(FoodPlan.user_id == user.id, FoodPlan.month == month))
    return FoodPlanOut(month=month, add=row.add if row else "", cut=row.cut if row else "")


def upsert_food(db: Session, user_id: int, month: str, add: str, cut: str) -> FoodPlan:
    row = db.scalar(select(FoodPlan).where(FoodPlan.user_id == user_id, FoodPlan.month == month))
    if row is None:
        row = FoodPlan(user_id=user_id, month=month)
        db.add(row)
    row.add, row.cut = add, cut
    return row


@router.put("/food/{month}", response_model=FoodPlanOut)
def put_food(month: MonthStr, body: FoodPlanIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    upsert_food(db, user.id, month, body.add, body.cut)
    db.commit()
    return FoodPlanOut(month=month, add=body.add, cut=body.cut)
