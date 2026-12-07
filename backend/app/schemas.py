from datetime import date as _date
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field

from .sankalps import EXPENSE_CATEGORIES


def _valid_date(v: str) -> str:
    _date.fromisoformat(v)  # raises ValueError -> 422
    return v


DateStr = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$"), AfterValidator(_valid_date)]
MonthStr = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]


class UserOut(BaseModel):
    id: int
    email: str
    name: str
    picture: str


class GoogleLogin(BaseModel):
    credential: str = Field(min_length=10)


class DevLogin(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    name: str = Field(default="", max_length=200)


class CheckinUpdate(BaseModel):
    """Partial update: send only the fields that changed."""
    done: bool | None = None
    note: str | None = Field(default=None, max_length=5000)
    qty: float | None = Field(default=None, ge=0, le=100000)
    clear_qty: bool = False


class CheckinOut(BaseModel):
    date: str
    sankalp_id: str
    done: bool
    note: str
    qty: float | None


class DiaryUpdate(BaseModel):
    text: str = Field(max_length=100000)


class ExpenseIn(BaseModel):
    date: DateStr
    amount: float = Field(gt=0, le=1e9)
    category: str = Field(default="Other")
    note: str = Field(default="", max_length=500)
    id: str | None = Field(default=None, max_length=40, pattern=r"^[A-Za-z0-9_-]+$")

    def clean_category(self) -> str:
        return self.category if self.category in EXPENSE_CATEGORIES else "Other"


class ExpenseOut(BaseModel):
    id: str
    date: str
    amount: float
    category: str
    note: str


class FoodPlanIn(BaseModel):
    add: str = Field(default="", max_length=300)
    cut: str = Field(default="", max_length=300)


class FoodPlanOut(FoodPlanIn):
    month: str


# ---- voice logging ------------------------------------------------------------------------------------------------

class VoiceParseIn(BaseModel):
    text: str = Field(min_length=2, max_length=6000)
    date: DateStr
    lang: str = Field(default="en", pattern=r"^(en|hi)$")


class VoiceCheckin(BaseModel):
    sankalp_id: str
    done: bool = True
    note: str = Field(default="", max_length=1000)
    qty: float | None = Field(default=None, ge=0, le=100000)


class VoiceExpense(BaseModel):
    amount: float = Field(gt=0, le=1e9)
    category: str = "Other"
    note: str = Field(default="", max_length=500)


class VoiceWisdom(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    source: str = Field(default="", max_length=200)


class VoiceProposal(BaseModel):
    """What the app understood from a spoken or pasted note. The person reviews and edits it before it is saved."""
    date: DateStr
    checkins: list[VoiceCheckin] = Field(default_factory=list, max_length=10)
    expenses: list[VoiceExpense] = Field(default_factory=list, max_length=30)
    diary: str = Field(default="", max_length=20000)
    wisdom: list[VoiceWisdom] = Field(default_factory=list, max_length=10)
    food_add: str = Field(default="", max_length=300)
    food_cut: str = Field(default="", max_length=300)
    engine: str = "basic"  # llm | basic (set by the server; ignored on commit)
    notice: str = ""  # "ai_limit" when the free daily AI allowance is used up (set by the server; ignored on commit)


class PrefsIn(BaseModel):
    tz: str | None = Field(default=None, max_length=64)
    reminder_enabled: bool | None = None
    reminder_time: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    season_theme: str | None = Field(default=None, pattern=r"^(auto|classic|spring|summer|monsoon|autumn|winter)$")


class WisdomIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)
    source: str = Field(default="", max_length=200)
    date: DateStr | None = None


class TokenIn(BaseModel):
    name: str = Field(default="", max_length=80)


class ShieldIn(BaseModel):
    date: DateStr
