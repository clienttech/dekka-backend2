from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import json
from decimal import Decimal, ROUND_HALF_UP

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_payload
from app.core.timeutils import as_utc
from app.models import Booking, BookingSlot, BookingStatus, Court, Facility, IdempotencyRecord, Match, MatchStatus, User


def _local_time(dt: datetime, tz_name: str) -> datetime:
    try:
        return dt.astimezone(ZoneInfo(tz_name))
    except ZoneInfoNotFoundError:
        raise HTTPException(500, "Facility has an invalid timezone configuration")


def create_booking(db: Session, user: User, court_id: str, starts_at: datetime, ends_at: datetime, idem_key: str | None):
    request_data = {"court_id": court_id, "starts_at": starts_at.isoformat(), "ends_at": ends_at.isoformat()}
    request_hash = hash_payload(json.dumps(request_data, sort_keys=True).encode())
    if idem_key:
        prior = db.query(IdempotencyRecord).filter_by(user_id=user.id, key=idem_key).first()
        if prior:
            if prior.request_hash != request_hash:
                raise HTTPException(409, "Idempotency key was already used with a different request")
            return prior.response_json, True
    court = db.get(Court, court_id)
    if court is None or not court.is_active:
        raise HTTPException(404, "Court not found")
    facility = db.get(Facility, court.facility_id)
    if facility is None or not facility.is_active:
        raise HTTPException(404, "Facility not found")
    start_utc, end_utc = starts_at.astimezone(timezone.utc), ends_at.astimezone(timezone.utc)
    if start_utc.minute not in (0, 30) or start_utc.second or start_utc.microsecond:
        raise HTTPException(422, "Booking start must align to a 30-minute UTC slot")
    now = datetime.now(timezone.utc)
    if start_utc <= now:
        raise HTTPException(422, "Bookings must start in the future")
    duration_minutes = int((end_utc - start_utc).total_seconds() // 60)
    if duration_minutes < 30 or duration_minutes > 480 or duration_minutes % 30:
        raise HTTPException(422, "Booking duration must be in 30-minute increments and no longer than 8 hours")
    overlap = db.query(Booking).filter(
        Booking.court_id == court_id,
        Booking.status == BookingStatus.confirmed,
        Booking.starts_at < end_utc,
        Booking.ends_at > start_utc,
    ).first()
    if overlap:
        raise HTTPException(409, "Court is not available for the requested time")
    potential_matches = db.query(Match).filter(
        Match.court_id == court_id,
        Match.status.in_([MatchStatus.open, MatchStatus.full]),
        Match.starts_at < end_utc,
        Match.starts_at >= start_utc - timedelta(hours=8),
    ).all()
    if any(as_utc(match.starts_at) + timedelta(minutes=match.duration_minutes) > start_utc for match in potential_matches):
        raise HTTPException(409, "Court is reserved for a match during the requested time")
    local_start, local_end = _local_time(start_utc, facility.timezone), _local_time(end_utc, facility.timezone)
    opening = datetime.strptime(facility.opening_time, "%H:%M").time()
    closing = datetime.strptime(facility.closing_time, "%H:%M").time()
    if local_start.date() != local_end.date() or local_start.time().replace(tzinfo=None) < opening or local_end.time().replace(tzinfo=None) > closing:
        raise HTTPException(422, "Requested time is outside facility working hours")
    price = (Decimal(str(court.price_per_hour)) * Decimal(duration_minutes) / Decimal(60)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    booking = Booking(user_id=user.id, court_id=court.id, starts_at=start_utc, ends_at=end_utc, total_price=price)
    try:
        db.add(booking)
        db.flush()
        cursor = start_utc
        while cursor < end_utc:
            db.add(BookingSlot(booking_id=booking.id, court_id=court.id, slot_start=cursor))
            cursor += timedelta(minutes=30)
        db.flush()
        response = {
            "id": booking.id, "user_id": booking.user_id, "court_id": booking.court_id,
            "starts_at": booking.starts_at.isoformat(), "ends_at": booking.ends_at.isoformat(),
            "total_price": float(booking.total_price), "status": booking.status.value,
            "created_at": booking.created_at.isoformat(),
        }
        if idem_key:
            db.add(IdempotencyRecord(user_id=user.id, key=idem_key, request_hash=request_hash, response_json=response))
        db.commit()
    except IntegrityError:
        db.rollback()
        prior = db.query(IdempotencyRecord).filter_by(user_id=user.id, key=idem_key).first() if idem_key else None
        if prior and prior.request_hash == request_hash:
            return prior.response_json, True
        raise HTTPException(409, "Court slot was booked concurrently")
    return response, False


def cancel_booking(db: Session, booking: Booking, user: User, reason: str | None):
    if booking.user_id != user.id and user.role.value not in ("admin", "staff"):
        raise HTTPException(403, "You cannot cancel this booking")
    if booking.status != BookingStatus.confirmed:
        raise HTTPException(409, "Only confirmed bookings can be cancelled")
    starts = booking.starts_at.replace(tzinfo=timezone.utc) if booking.starts_at.tzinfo is None else booking.starts_at
    if user.role.value not in ("admin", "staff") and (starts - datetime.now(timezone.utc)).total_seconds() < 24 * 3600:
        raise HTTPException(422, "Bookings can only be cancelled at least 24 hours in advance")
    booking.status = BookingStatus.cancelled
    booking.cancelled_at = datetime.now(timezone.utc)
    booking.cancellation_reason = reason
    db.query(BookingSlot).filter(BookingSlot.booking_id == booking.id).delete(synchronize_session=False)
    db.commit()
    db.refresh(booking)
    return booking
