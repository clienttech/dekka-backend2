from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, model_validator


class APIModel(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)


class PitchOut(APIModel):
    id: str
    slug: str
    name: str
    size: int
    price_per_hour: float
    opening_time: str
    closing_time: str
    timezone: str
    image_url: str | None
    is_active: bool


class BookingRequest(BaseModel):
    pitch_id: str
    starts_at: datetime
    ends_at: datetime

    @model_validator(mode="after")
    def valid_times(self):
        if self.starts_at.tzinfo is None or self.ends_at.tzinfo is None:
            raise ValueError("Timezone-aware timestamps are required")
        if self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be later than starts_at")
        return self


class BookingOut(APIModel):
    id: str
    user_id: str
    pitch_id: str
    pitch_name: str
    pitch_slug: str
    pitch_image_url: str | None
    starts_at: datetime
    ends_at: datetime
    amount: float
    status: str
    created_at: datetime


class CancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class PaymentRequest(BaseModel):
    booking_id: str
    provider: str = Field(default="cash", pattern="^(cash|mock)$")


class PaymentOut(APIModel):
    id: str
    booking_id: str
    user_id: str
    amount: float
    currency: str
    provider: str
    provider_reference: str | None
    status: str
    paid_at: datetime | None


class MatchRequest(BaseModel):
    pitch_id: str
    starts_at: datetime
    duration_minutes: int = Field(ge=30, le=480)
    max_players: int = Field(ge=2, le=22)
    description: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def valid_start(self):
        if not self.starts_at.tzinfo or self.duration_minutes % 30:
            raise ValueError("Timezone-aware start and 30-minute duration increments are required")
        return self


class MatchOut(APIModel):
    id: str
    pitch_id: str
    pitch_name: str
    pitch_slug: str
    pitch_image_url: str | None
    host_id: str
    host_name: str
    player_count: int
    starts_at: datetime
    duration_minutes: int
    max_players: int
    status: str
    description: str | None


class ChatMessageOut(APIModel):
    id: str
    match_id: str
    sender_id: str
    sender_name: str
    body: str
    created_at: datetime


class ChatRequest(BaseModel):
    body: str = Field(min_length=1, max_length=2000)


class RatingRequest(BaseModel):
    score: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=1000)


class LineupPlayer(BaseModel):
    user_id: str
    position: str = Field(min_length=1, max_length=40)
    jersey_number: int | None = Field(default=None, ge=1, le=99)


class LineupRequest(BaseModel):
    players: list[LineupPlayer] = Field(min_length=1, max_length=22)


class LeagueRequest(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    starts_at: datetime
    ends_at: datetime
    max_teams: int = Field(default=8, ge=2, le=128)

    @model_validator(mode="after")
    def valid_window(self):
        if not self.starts_at.tzinfo or not self.ends_at.tzinfo or self.ends_at <= self.starts_at:
            raise ValueError("League dates must be timezone-aware and end after start")
        return self


class TeamRegistration(BaseModel):
    team_name: str = Field(min_length=2, max_length=120)
