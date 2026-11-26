import re
import unicodedata
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.core.timeutils import as_utc
from app.db.session import get_db
from app.models import BookingStatus, Pitch, PitchBooking, User
from app.schemas.admin_pitch import AdminPitchCreate, AdminPitchOut, AdminPitchUpdate
from app.schemas.dekka import PitchOut

router = APIRouter(prefix="/admin/pitches", tags=["admin pitches"])
ALLOWED_PITCH_SIZES = {5, 7}
UPLOADS_PATH = "/media/"


def fail(status: int, message_key: str, details: dict | None = None):
    raise HTTPException(
        status_code=status,
        detail={"message_key": message_key, "details": details or {}},
    )


def generated_slug(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name).strip().lower()
    slug = re.sub(r"[^\w-]+", "-", normalized, flags=re.UNICODE).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return slug[:40].rstrip("-")


def validate_image_url(image_url: str | None, request: Request):
    if image_url is None:
        return
    try:
        parsed = urlsplit(image_url)
    except ValueError:
        fail(422, "pitch_image_url_invalid", {"field": "image_url"})

    if parsed.scheme or parsed.netloc:
        valid_origin = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname is not None
            and parsed.hostname.lower() == (request.url.hostname or "").lower()
            and parsed.username is None
            and parsed.password is None
        )
    else:
        valid_origin = not image_url.startswith("//")

    decoded_path = unquote(parsed.path)
    if (
        not valid_origin
        or not decoded_path.startswith(UPLOADS_PATH)
        or any(part in {".", ".."} for part in decoded_path.split("/"))
        or parsed.query
        or parsed.fragment
    ):
        fail(422, "pitch_image_url_invalid", {"field": "image_url"})


def validate_pitch_values(values: dict, request: Request):
    if "name" in values:
        if not isinstance(values["name"], str) or not values["name"].strip() or len(values["name"].strip()) > 100:
            fail(422, "pitch_name_invalid", {"field": "name"})
        values["name"] = values["name"].strip()

    if "slug" in values and values["slug"] is not None:
        slug = values["slug"]
        if not isinstance(slug, str) or not re.fullmatch(r"[\w-]{1,40}", slug, flags=re.UNICODE):
            fail(422, "pitch_slug_invalid", {"field": "slug"})
        values["slug"] = slug.strip()

    if "size" in values and (not isinstance(values["size"], int) or isinstance(values["size"], bool) or values["size"] not in ALLOWED_PITCH_SIZES):
        fail(422, "pitch_size_invalid", {"field": "size", "allowed": sorted(ALLOWED_PITCH_SIZES)})

    if "price_per_hour" in values:
        try:
            price = Decimal(str(values["price_per_hour"]))
        except (InvalidOperation, ValueError):
            fail(422, "pitch_price_invalid", {"field": "price_per_hour"})
        if not price.is_finite() or price <= 0:
            fail(422, "pitch_price_invalid", {"field": "price_per_hour"})
        values["price_per_hour"] = price

    for field in ("opening_time", "closing_time"):
        if field in values:
            value = values[field]
            try:
                parsed_time = time.fromisoformat(value) if isinstance(value, str) else None
            except ValueError:
                parsed_time = None
            if parsed_time is None or parsed_time.second or parsed_time.microsecond or len(value) != 5:
                fail(422, f"pitch_{field}_invalid", {"field": field})

    if "timezone" in values:
        if not isinstance(values["timezone"], str):
            fail(422, "pitch_timezone_invalid", {"field": "timezone"})
        try:
            ZoneInfo(values["timezone"])
        except (ValueError, ZoneInfoNotFoundError):
            fail(422, "pitch_timezone_invalid", {"field": "timezone"})

    if "image_url" in values:
        if values["image_url"] is not None and not isinstance(values["image_url"], str):
            fail(422, "pitch_image_url_invalid", {"field": "image_url"})
        validate_image_url(values["image_url"], request)

    if "is_active" in values and not isinstance(values["is_active"], bool):
        fail(422, "pitch_is_active_invalid", {"field": "is_active"})

    opening = values.get("opening_time")
    closing = values.get("closing_time")
    if opening is not None and closing is not None and time.fromisoformat(opening) >= time.fromisoformat(closing):
        fail(422, "pitch_hours_invalid", {"fields": ["opening_time", "closing_time"]})


def check_slug(db: Session, slug: str, exclude_pitch_id: str | None = None):
    query = db.query(Pitch.id).filter(Pitch.slug == slug)
    if exclude_pitch_id:
        query = query.filter(Pitch.id != exclude_pitch_id)
    if query.first():
        fail(409, "pitch_slug_taken", {"field": "slug"})


def upcoming_bookings_count(db: Session, pitch_id: str) -> int:
    now = datetime.now(timezone.utc)
    return db.query(PitchBooking.id).filter(
        PitchBooking.pitch_id == pitch_id,
        PitchBooking.status == BookingStatus.confirmed,
        PitchBooking.starts_at >= now,
    ).count()


@router.get("", response_model=list[PitchOut])
def list_admin_pitches(
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles("admin", "staff")),
):
    return db.query(Pitch).order_by(Pitch.size, Pitch.name).all()


@router.post("", response_model=AdminPitchOut, status_code=201)
def create_admin_pitch(
    payload: AdminPitchCreate,
    request: Request,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles("admin", "staff")),
):
    values = payload.model_dump()
    validate_pitch_values(values, request)
    values["slug"] = values["slug"] or generated_slug(values["name"])
    if not values["slug"]:
        fail(422, "pitch_slug_invalid", {"field": "slug"})
    check_slug(db, values["slug"])
    if time.fromisoformat(values["opening_time"]) >= time.fromisoformat(values["closing_time"]):
        fail(422, "pitch_hours_invalid", {"fields": ["opening_time", "closing_time"]})
    pitch = Pitch(**values)
    db.add(pitch)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        check_slug(db, values["slug"])
        raise
    db.refresh(pitch)
    return {**pitch.__dict__, "upcoming_bookings_count": 0}


@router.patch("/{pitch_id}", response_model=AdminPitchOut)
def update_admin_pitch(
    pitch_id: str,
    payload: AdminPitchUpdate,
    request: Request,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles("admin", "staff")),
):
    pitch = db.get(Pitch, pitch_id)
    if pitch is None:
        fail(404, "pitch_not_found")
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        fail(422, "pitch_update_empty")
    validate_pitch_values(changes, request)
    for field in ("name", "size", "price_per_hour", "opening_time", "closing_time", "timezone", "is_active"):
        if field in changes and changes[field] is None:
            key = {
                "name": "pitch_name_invalid",
                "size": "pitch_size_invalid",
                "price_per_hour": "pitch_price_invalid",
                "opening_time": "pitch_opening_time_invalid",
                "closing_time": "pitch_closing_time_invalid",
                "timezone": "pitch_timezone_invalid",
                "is_active": "pitch_is_active_invalid",
            }[field]
            fail(422, key, {"field": field})

    opening = changes.get("opening_time", pitch.opening_time)
    closing = changes.get("closing_time", pitch.closing_time)
    if time.fromisoformat(opening) >= time.fromisoformat(closing):
        fail(422, "pitch_hours_invalid", {"fields": ["opening_time", "closing_time"]})
    for field, value in changes.items():
        setattr(pitch, field, value)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise
    db.refresh(pitch)
    return {
        **pitch.__dict__,
        "upcoming_bookings_count": upcoming_bookings_count(db, pitch.id),
    }
