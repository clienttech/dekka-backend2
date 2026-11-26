from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.timeutils import as_utc
from app.db.session import get_db
from app.models import Booking, BookingStatus, Court, Facility, Match, MatchStatus, User
from app.schemas.api import BookingCreate, BookingOut, CancelBooking
from app.services.bookings import cancel_booking, create_booking
from app.services.notifications import manager

router = APIRouter(prefix="/bookings", tags=["bookings"])


@router.get("/availability")
def availability(court_id: str, day: date, duration_minutes: int = Query(default=60, ge=30, le=480)):
    from app.db.session import SessionLocal
    db = SessionLocal()
    try:
        court = db.get(Court, court_id)
        if not court or not court.is_active:
            raise HTTPException(404, "Court not found")
        facility = db.get(Facility, court.facility_id)
        if not facility or not facility.is_active:
            raise HTTPException(404, "Facility not found")
        tz = ZoneInfo(facility.timezone)
        open_at = datetime.combine(day, time.fromisoformat(facility.opening_time), tzinfo=tz)
        close_at = datetime.combine(day, time.fromisoformat(facility.closing_time), tzinfo=tz)
        step = timedelta(minutes=30)
        duration = timedelta(minutes=duration_minutes)
        starts = []
        cursor = open_at
        while cursor + duration <= close_at:
            end = cursor + duration
            start_utc, end_utc = cursor.astimezone(timezone.utc), end.astimezone(timezone.utc)
            overlap = db.query(Booking.id).filter(
                Booking.court_id == court_id, Booking.status == BookingStatus.confirmed,
                Booking.starts_at < end_utc, Booking.ends_at > start_utc,
            ).first()
            potential_matches = db.query(Match).filter(
                Match.court_id == court_id,
                Match.status.in_([MatchStatus.open, MatchStatus.full]),
                Match.starts_at < end_utc,
                Match.starts_at >= start_utc - timedelta(hours=8),
            ).all()
            match_overlap = any(
                as_utc(candidate.starts_at) + timedelta(minutes=candidate.duration_minutes) > start_utc
                for candidate in potential_matches
            )
            if not overlap and not match_overlap and start_utc > datetime.now(timezone.utc):
                starts.append({"starts_at": start_utc.isoformat(), "ends_at": end_utc.isoformat(),
                               "price": round(court.price_per_hour * duration_minutes / 60, 2)})
            cursor += step
        return {"court_id": court_id, "date": day.isoformat(), "slots": starts}
    finally:
        db.close()


@router.post("", response_model=BookingOut, status_code=201)
async def book(payload: BookingCreate, idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
               db: Session = Depends(get_db), user: User = Depends(current_user)):
    if idempotency_key and (len(idempotency_key) > 128 or not idempotency_key.strip()):
        raise HTTPException(422, "Idempotency-Key must be 1-128 characters")
    result, replayed = create_booking(db, user, payload.court_id, payload.starts_at, payload.ends_at, idempotency_key)
    if not replayed:
        await manager.send_user(user.id, {"type": "booking.confirmed", "booking": result})
    return result


@router.get("", response_model=list[BookingOut])
def my_bookings(status: BookingStatus | None = None, db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = db.query(Booking).filter(Booking.user_id == user.id)
    if status:
        query = query.filter(Booking.status == status)
    return query.order_by(Booking.starts_at.desc()).all()


@router.get("/{booking_id}", response_model=BookingOut)
def get_booking(booking_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(404, "Booking not found")
    if booking.user_id != user.id and user.role.value not in ("admin", "staff"):
        raise HTTPException(403, "You cannot view this booking")
    return booking


@router.post("/{booking_id}/cancel", response_model=BookingOut)
def cancel(booking_id: str, payload: CancelBooking, db: Session = Depends(get_db), user: User = Depends(current_user)):
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(404, "Booking not found")
    return cancel_booking(db, booking, user, payload.reason)
