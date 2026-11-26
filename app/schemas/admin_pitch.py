from decimal import Decimal

from pydantic import BaseModel, ConfigDict, StrictBool, StrictInt

from app.schemas.dekka import PitchOut


class AdminPitchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    slug: str | None = None
    size: StrictInt
    price_per_hour: Decimal
    opening_time: str
    closing_time: str
    timezone: str = "Africa/Cairo"
    image_url: str | None = None
    is_active: StrictBool = True


class AdminPitchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    size: StrictInt | None = None
    price_per_hour: Decimal | None = None
    opening_time: str | None = None
    closing_time: str | None = None
    timezone: str | None = None
    image_url: str | None = None
    is_active: StrictBool | None = None


class AdminPitchOut(PitchOut):
    upcoming_bookings_count: int
