from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


class UserCreate(BaseModel):
    email: EmailStr | None = None
    full_name: str = Field(min_length=2, max_length=160)
    phone: str | None = Field(default=None, min_length=7, max_length=40)
    password: str = Field(min_length=8, max_length=72)

    @model_validator(mode="after")
    def require_contact(self):
        if not self.email and not self.phone:
            raise ValueError("Provide email or phone")
        return self


class UserUpdate(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    phone: str | None = Field(default=None, max_length=40)


class LoginRequest(BaseModel):
    email: EmailStr | None = None
    phone: str | None = None
    password: str

    @model_validator(mode="after")
    def require_identity(self):
        if not self.email and not self.phone:
            raise ValueError("Provide email or phone")
        return self


class RefreshRequest(BaseModel):
    refresh_token: str


class UserOut(ORMModel):
    id: str
    email: EmailStr
    full_name: str
    phone: str | None
    role: str
    is_active: bool


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


class FacilityCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    description: str | None = None
    address: str = Field(min_length=3, max_length=300)
    city: str = Field(min_length=2, max_length=120)
    phone: str | None = None
    timezone: str = "UTC"
    opening_time: str = Field(default="06:00", pattern=r"^\d{2}:\d{2}$")
    closing_time: str = Field(default="23:00", pattern=r"^\d{2}:\d{2}$")

    @model_validator(mode="after")
    def valid_schedule(self):
        try:
            opening = time.fromisoformat(self.opening_time)
            closing = time.fromisoformat(self.closing_time)
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("Facility timezone and working hours must be valid")
        if closing <= opening:
            raise ValueError("closing_time must be later than opening_time")
        return self


class FacilityOut(ORMModel):
    id: str
    name: str
    description: str | None
    address: str
    city: str
    phone: str | None
    timezone: str
    opening_time: str
    closing_time: str
    is_active: bool


class FacilityUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = None
    address: str | None = Field(default=None, min_length=3, max_length=300)
    city: str | None = Field(default=None, min_length=2, max_length=120)
    phone: str | None = None
    timezone: str | None = None
    opening_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    closing_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")


class CourtCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    sport: str = Field(min_length=2, max_length=60)
    surface: str | None = None
    capacity: int = Field(default=2, ge=2, le=100)
    price_per_hour: float = Field(gt=0, le=100000)
    is_indoor: bool = False


class CourtUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    sport: str | None = Field(default=None, min_length=2, max_length=60)
    surface: str | None = None
    capacity: int | None = Field(default=None, ge=2, le=100)
    price_per_hour: float | None = Field(default=None, gt=0, le=100000)
    is_indoor: bool | None = None


class CourtOut(ORMModel):
    id: str
    facility_id: str
    name: str
    sport: str
    surface: str | None
    capacity: int
    price_per_hour: float
    is_indoor: bool
    is_active: bool


class BookingCreate(BaseModel):
    court_id: str
    starts_at: datetime
    ends_at: datetime

    @model_validator(mode="after")
    def valid_interval(self):
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("Booking times must include a timezone")
        start_utc = self.starts_at.astimezone(timezone.utc)
        if start_utc.minute not in (0, 30) or start_utc.second or start_utc.microsecond:
            raise ValueError("Booking start must align to a 30-minute UTC slot")
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class BookingOut(ORMModel):
    id: str
    user_id: str
    court_id: str
    starts_at: datetime
    ends_at: datetime
    total_price: float
    status: str
    created_at: datetime


class CancelBooking(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class MatchCreate(BaseModel):
    facility_id: str
    court_id: str
    starts_at: datetime
    duration_minutes: int = Field(ge=30, le=480)
    max_players: int = Field(ge=2, le=100)
    skill_level: str | None = Field(default=None, max_length=40)
    description: str | None = None

    @model_validator(mode="after")
    def valid_start_time(self):
        if self.starts_at.tzinfo is None:
            raise ValueError("Match start time must include a timezone")
        start_utc = self.starts_at.astimezone(timezone.utc)
        if start_utc.minute not in (0, 30) or start_utc.second or start_utc.microsecond:
            raise ValueError("Match start must align to a 30-minute UTC slot")
        if self.duration_minutes % 30:
            raise ValueError("Match duration must use 30-minute increments")
        return self


class MatchOut(ORMModel):
    id: str
    host_id: str
    facility_id: str
    court_id: str
    starts_at: datetime
    duration_minutes: int
    max_players: int
    skill_level: str | None
    description: str | None
    status: str
    created_at: datetime


class RatingCreate(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class RatingOut(ORMModel):
    id: str
    booking_id: str
    user_id: str
    score: int
    comment: str | None


class LeagueCreate(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    sport: str = Field(min_length=2, max_length=60)
    description: str | None = None
    starts_at: datetime
    ends_at: datetime
    max_teams: int = Field(default=16, ge=2, le=256)

    @model_validator(mode="after")
    def valid_dates(self):
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None or self.ends_at <= self.starts_at:
            raise ValueError("League dates must be timezone-aware and end after start")
        return self


class LeagueOut(ORMModel):
    id: str
    name: str
    sport: str
    description: str | None
    starts_at: datetime
    ends_at: datetime
    max_teams: int
    status: str


class TeamCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class TeamOut(ORMModel):
    id: str
    league_id: str
    name: str
    captain_id: str


class Message(BaseModel):
    message: str
