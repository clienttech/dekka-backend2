from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import uuid4
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import current_user, require_roles
from app.core.timeutils import as_utc
from app.db.session import get_db
from app.models import (
    BookingRating, BookingStatus, ChatMessage, DekkaMatch, DekkaMatchPlayer,
    DekkaNotification, IdempotencyRecord, LeagueRegistration, LeagueSeason, LeagueStatus,
    MatchLineup, MatchStatus, Payment, PaymentStatus, Pitch, PitchBooking,
    PitchBookingSlot, User,
)
from app.schemas.dekka import (
    BookingOut, BookingRequest, CancelRequest, ChatMessageOut, ChatRequest, LeagueRequest,
    LineupRequest, MatchOut, MatchRequest, PaymentOut, PaymentRequest,
    PitchOut, RatingRequest, TeamRegistration,
)
from app.services.notifications import manager
from app.services.present import present_booking, present_bookings, present_chat, present_match, present_matches
from app.core.security import hash_payload

router = APIRouter(tags=["Dekka sports"])


def fail(status: int, key: str, details=None):
    raise HTTPException(status_code=status, detail={"message_key": key, "details": details or {}})


def notify(db: Session, user_id: str, key: str, details: dict):
    item = DekkaNotification(user_id=user_id, message_key=key, details=details)
    db.add(item)
    db.flush()
    return item


def get_pitch(db: Session, pitch_id: str) -> Pitch:
    pitch = db.query(Pitch).filter(Pitch.id == pitch_id, Pitch.is_active.is_(True)).first()
    if not pitch:
        pitch = db.query(Pitch).filter(Pitch.slug == pitch_id, Pitch.is_active.is_(True)).first()
    if not pitch:
        fail(404, "pitch_not_found")
    return pitch


def get_booking(db: Session, booking_id: str) -> PitchBooking:
    booking = db.get(PitchBooking, booking_id)
    if not booking:
        fail(404, "booking_not_found")
    return booking


def is_pitch_busy(db: Session, pitch_id: str, starts: datetime, ends: datetime) -> bool:
    booking = db.query(PitchBooking.id).filter(
        PitchBooking.pitch_id == pitch_id,
        PitchBooking.status == BookingStatus.confirmed,
        PitchBooking.starts_at < ends,
        PitchBooking.ends_at > starts,
    ).first()
    if booking:
        return True
    active_matches = db.query(DekkaMatch).filter(
        DekkaMatch.pitch_id == pitch_id,
        DekkaMatch.status.in_([MatchStatus.open, MatchStatus.full]),
        DekkaMatch.starts_at < ends,
        DekkaMatch.starts_at >= starts - timedelta(hours=8),
    ).all()
    return any(as_utc(match.starts_at) + timedelta(minutes=match.duration_minutes) > starts for match in active_matches)


@router.get("/pitches", response_model=list[PitchOut])
def pitches(db: Session = Depends(get_db)):
    return db.query(Pitch).filter(Pitch.is_active.is_(True)).order_by(Pitch.size).all()


@router.get("/pitches/{pitch_id}", response_model=PitchOut)
def pitch_detail(pitch_id: str, db: Session = Depends(get_db)):
    return get_pitch(db, pitch_id)


@router.get("/pitches/{pitch_id}/availability")
def pitch_availability(
    pitch_id: str,
    day: date = Query(...),
    duration_minutes: int = Query(60, ge=30, le=480),
    db: Session = Depends(get_db),
):
    pitch = get_pitch(db, pitch_id)
    local_zone = ZoneInfo(pitch.timezone)
    opening = time.fromisoformat(pitch.opening_time)
    closing = time.fromisoformat(pitch.closing_time)
    cursor = datetime.combine(day, opening, tzinfo=local_zone)
    close_at = datetime.combine(day, closing, tzinfo=local_zone)
    duration = timedelta(minutes=duration_minutes)
    slots = []
    while cursor + duration <= close_at:
        start_utc, end_utc = cursor.astimezone(timezone.utc), (cursor + duration).astimezone(timezone.utc)
        if start_utc > datetime.now(timezone.utc) and not is_pitch_busy(db, pitch.id, start_utc, end_utc):
            amount = (Decimal(str(pitch.price_per_hour)) * Decimal(duration_minutes) / 60).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            slots.append({"starts_at": start_utc.isoformat(), "ends_at": end_utc.isoformat(), "amount": float(amount)})
        cursor += timedelta(minutes=30)
    return {"pitch": pitch.slug, "date": day.isoformat(), "slots": slots}


@router.post("/bookings", response_model=BookingOut, status_code=201)
async def create_booking(
    payload: BookingRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(current_user),
):
    if idempotency_key is not None and (not idempotency_key.strip() or len(idempotency_key) > 128):
        fail(422, "invalid_idempotency_key")
    starts, ends = as_utc(payload.starts_at), as_utc(payload.ends_at)
    minutes = int((ends - starts).total_seconds() // 60)
    if starts <= datetime.now(timezone.utc):
        fail(422, "booking_must_be_future")
    if starts.minute not in (0, 30) or starts.second or starts.microsecond or minutes < 30 or minutes > 480 or minutes % 30:
        fail(422, "invalid_booking_duration")
    pitch = get_pitch(db, payload.pitch_id)
    tz = ZoneInfo(pitch.timezone)
    local_start, local_end = starts.astimezone(tz), ends.astimezone(tz)
    opening, closing = time.fromisoformat(pitch.opening_time), time.fromisoformat(pitch.closing_time)
    if local_start.date() != local_end.date() or local_start.time().replace(tzinfo=None) < opening or local_end.time().replace(tzinfo=None) > closing:
        fail(422, "outside_pitch_hours")
    fingerprint = hash_payload(f"{pitch.id}|{starts.isoformat()}|{ends.isoformat()}".encode())
    if idempotency_key:
        record = db.query(IdempotencyRecord).filter_by(user_id=user.id, key=idempotency_key).first()
        if record:
            if record.request_hash != fingerprint:
                fail(409, "idempotency_key_reused")
            return present_booking(db, get_booking(db, record.response_json["booking_id"]))
    if is_pitch_busy(db, pitch.id, starts, ends):
        fail(409, "pitch_slot_unavailable")
    amount = (Decimal(str(pitch.price_per_hour)) * Decimal(minutes) / 60).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    booking = PitchBooking(user_id=user.id, pitch_id=pitch.id, starts_at=starts, ends_at=ends, amount=amount)
    try:
        db.add(booking)
        db.flush()
        cursor = starts
        while cursor < ends:
            db.add(PitchBookingSlot(booking_id=booking.id, pitch_id=pitch.id, slot_start=cursor))
            cursor += timedelta(minutes=30)
        if idempotency_key:
            db.add(IdempotencyRecord(
                user_id=user.id, key=idempotency_key, request_hash=fingerprint,
                response_json={"booking_id": booking.id},
            ))
        notify(db, user.id, "booking.created", {"booking_id": booking.id, "pitch": pitch.slug})
        db.commit()
        db.refresh(booking)
    except IntegrityError:
        db.rollback()
        if idempotency_key:
            record = db.query(IdempotencyRecord).filter_by(user_id=user.id, key=idempotency_key).first()
            if record and record.request_hash == fingerprint:
                return present_booking(db, get_booking(db, record.response_json["booking_id"]))
        fail(409, "pitch_slot_unavailable")
    await manager.send_user(user.id, {"type": "booking.created", "booking_id": booking.id})
    return present_booking(db, booking)


@router.get("/bookings", response_model=list[BookingOut])
def list_bookings(db: Session = Depends(get_db), user: User = Depends(current_user)):
    rows = db.query(PitchBooking).filter(PitchBooking.user_id == user.id).order_by(PitchBooking.starts_at.desc()).all()
    return present_bookings(db, rows)


@router.get("/bookings/{booking_id}", response_model=BookingOut)
def booking_detail(booking_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    booking = get_booking(db, booking_id)
    if booking.user_id != user.id and user.role.value not in ("admin", "staff"):
        fail(403, "forbidden")
    return present_booking(db, booking)


@router.post("/bookings/{booking_id}/cancel", response_model=BookingOut)
def cancel_booking(booking_id: str, payload: CancelRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    booking = get_booking(db, booking_id)
    if booking.user_id != user.id and user.role.value not in ("admin", "staff"):
        fail(403, "forbidden")
    if booking.status != BookingStatus.confirmed:
        fail(409, "booking_not_cancellable")
    starts = as_utc(booking.starts_at)
    if user.role.value not in ("admin", "staff") and starts - datetime.now(timezone.utc) < timedelta(hours=24):
        fail(422, "cancellation_window_closed")
    booking.status = BookingStatus.cancelled
    booking.cancelled_at = datetime.now(timezone.utc)
    booking.cancel_reason = payload.reason
    db.query(PitchBookingSlot).filter(PitchBookingSlot.booking_id == booking.id).delete(synchronize_session=False)
    payment = db.query(Payment).filter(Payment.booking_id == booking.id, Payment.status == PaymentStatus.paid).first()
    if payment:
        payment.status = PaymentStatus.refunded
    db.commit()
    db.refresh(booking)
    return present_booking(db, booking)


@router.post("/payments", response_model=PaymentOut, status_code=201)
def create_payment(payload: PaymentRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    booking = get_booking(db, payload.booking_id)
    if booking.user_id != user.id:
        fail(403, "forbidden")
    if booking.status != BookingStatus.confirmed:
        fail(409, "booking_not_payable")
    existing = db.query(Payment).filter_by(booking_id=booking.id).first()
    if existing:
        fail(409, "payment_already_exists")
    payment = Payment(
        booking_id=booking.id, user_id=user.id, amount=booking.amount,
        currency="EGP", provider=payload.provider,
        provider_reference=f"dekka-{uuid4().hex}", status=PaymentStatus.pending,
    )
    db.add(payment)
    db.commit()
    db.refresh(payment)
    return payment


@router.get("/payments", response_model=list[PaymentOut])
def list_payments(db: Session = Depends(get_db), user: User = Depends(current_user)):
    query = db.query(Payment)
    if user.role.value not in ("admin", "staff"):
        query = query.filter(Payment.user_id == user.id)
    return query.order_by(Payment.created_at.desc()).all()


@router.get("/payments/{payment_id}", response_model=PaymentOut)
def payment_detail(payment_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    payment = db.get(Payment, payment_id)
    if not payment:
        fail(404, "payment_not_found")
    if payment.user_id != user.id and user.role.value not in ("admin", "staff"):
        fail(403, "forbidden")
    return payment


@router.post("/payments/{payment_id}/settle", response_model=PaymentOut)
def settle_payment(payment_id: str, paid: bool = True, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    payment = db.get(Payment, payment_id)
    if not payment:
        fail(404, "payment_not_found")
    if payment.status != PaymentStatus.pending:
        fail(409, "payment_not_pending")
    payment.status = PaymentStatus.paid if paid else PaymentStatus.failed
    payment.paid_at = datetime.now(timezone.utc) if paid else None
    notify(db, payment.user_id, "payment.updated", {"payment_id": payment.id, "status": payment.status.value})
    db.commit()
    db.refresh(payment)
    return payment


@router.get("/matches", response_model=list[MatchOut])
def list_matches(status: MatchStatus = MatchStatus.open, db: Session = Depends(get_db)):
    rows = db.query(DekkaMatch).filter(DekkaMatch.status == status).order_by(DekkaMatch.starts_at).all()
    return present_matches(db, rows)


@router.post("/matches", response_model=MatchOut, status_code=201)
def create_match(payload: MatchRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    pitch = get_pitch(db, payload.pitch_id)
    starts = as_utc(payload.starts_at)
    ends = starts + timedelta(minutes=payload.duration_minutes)
    if starts <= datetime.now(timezone.utc) or payload.max_players > pitch.size:
        fail(422, "invalid_match")
    local_start, local_end = starts.astimezone(ZoneInfo(pitch.timezone)), ends.astimezone(ZoneInfo(pitch.timezone))
    if local_start.date() != local_end.date() or local_start.time().replace(tzinfo=None) < time.fromisoformat(pitch.opening_time) or local_end.time().replace(tzinfo=None) > time.fromisoformat(pitch.closing_time):
        fail(422, "outside_pitch_hours")
    if is_pitch_busy(db, pitch.id, starts, ends):
        fail(409, "pitch_slot_unavailable")
    match = DekkaMatch(pitch_id=pitch.id, host_id=user.id, starts_at=starts, **payload.model_dump(exclude={"pitch_id", "starts_at"}))
    db.add(match)
    db.flush()
    db.add(DekkaMatchPlayer(match_id=match.id, user_id=user.id))
    cursor = starts
    while cursor < ends:
        db.add(PitchBookingSlot(pitch_id=pitch.id, match_id=match.id, slot_start=cursor))
        cursor += timedelta(minutes=30)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        fail(409, "pitch_slot_unavailable")
    db.refresh(match)
    return present_match(db, match)


@router.get("/matches/{match_id}", response_model=MatchOut)
def match_detail(match_id: str, db: Session = Depends(get_db)):
    match = db.get(DekkaMatch, match_id)
    if not match:
        fail(404, "match_not_found")
    return present_match(db, match)


@router.post("/matches/{match_id}/join")
def join_match(match_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    match = db.query(DekkaMatch).filter_by(id=match_id).with_for_update().first()
    if not match:
        fail(404, "match_not_found")
    if match.status != MatchStatus.open or as_utc(match.starts_at) <= datetime.now(timezone.utc):
        fail(409, "match_not_open")
    if db.query(DekkaMatchPlayer).filter_by(match_id=match.id, user_id=user.id).first():
        fail(409, "already_joined")
    count = db.query(func.count(DekkaMatchPlayer.id)).filter_by(match_id=match.id).scalar()
    if count >= match.max_players:
        match.status = MatchStatus.full
        db.commit()
        fail(409, "match_full")
    db.add(DekkaMatchPlayer(match_id=match.id, user_id=user.id))
    if count + 1 >= match.max_players:
        match.status = MatchStatus.full
    notify(db, match.host_id, "match.player_joined", {"match_id": match.id, "user_id": user.id})
    db.commit()
    return {"message_key": "match_joined", "match_id": match.id}


@router.delete("/matches/{match_id}/join")
def leave_match(match_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    match = db.get(DekkaMatch, match_id)
    if not match:
        fail(404, "match_not_found")
    if match.host_id == user.id:
        fail(422, "host_must_cancel_match")
    member = db.query(DekkaMatchPlayer).filter_by(match_id=match_id, user_id=user.id).first()
    if not member:
        fail(404, "match_membership_not_found")
    db.delete(member)
    if match.status == MatchStatus.full:
        match.status = MatchStatus.open
    db.commit()
    return {"message_key": "match_left"}


@router.post("/matches/{match_id}/cancel")
def cancel_match(match_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    match = db.get(DekkaMatch, match_id)
    if not match:
        fail(404, "match_not_found")
    if match.host_id != user.id and user.role.value not in ("admin", "staff"):
        fail(403, "forbidden")
    if match.status in (MatchStatus.cancelled, MatchStatus.completed):
        fail(409, "match_not_cancellable")
    match.status = MatchStatus.cancelled
    db.query(PitchBookingSlot).filter(PitchBookingSlot.match_id == match.id).delete(synchronize_session=False)
    db.commit()
    return {"message_key": "match_cancelled"}


@router.get("/matches/{match_id}/players")
def match_players(match_id: str, db: Session = Depends(get_db)):
    if not db.get(DekkaMatch, match_id):
        fail(404, "match_not_found")
    return [
        {"user_id": player.user_id, "full_name": db.get(User, player.user_id).full_name, "joined_at": player.joined_at}
        for player in db.query(DekkaMatchPlayer).filter_by(match_id=match_id).order_by(DekkaMatchPlayer.joined_at).all()
    ]


@router.get("/matches/{match_id}/chat", response_model=list[ChatMessageOut])
@router.get("/chat/{match_id}", response_model=list[ChatMessageOut])
def get_chat(match_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not db.query(DekkaMatchPlayer).filter_by(match_id=match_id, user_id=user.id).first():
        fail(403, "match_membership_required")
    rows = db.query(ChatMessage).filter_by(match_id=match_id).order_by(ChatMessage.created_at).limit(200).all()
    return present_chat(db, rows)


@router.post("/matches/{match_id}/chat", response_model=ChatMessageOut, status_code=201)
@router.post("/chat/{match_id}", response_model=ChatMessageOut, status_code=201)
async def post_chat(match_id: str, payload: ChatRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    if not db.query(DekkaMatchPlayer).filter_by(match_id=match_id, user_id=user.id).first():
        fail(403, "match_membership_required")
    item = ChatMessage(match_id=match_id, sender_id=user.id, body=payload.body.strip())
    db.add(item)
    db.commit()
    db.refresh(item)
    players = db.query(DekkaMatchPlayer).filter_by(match_id=match_id).all()
    for player in players:
        if player.user_id != user.id:
            await manager.send_user(player.user_id, {"type": "chat.message", "match_id": match_id, "message_id": item.id})
    return present_chat(db, [item])[0]


@router.put("/matches/{match_id}/lineup")
@router.put("/lineups/{match_id}")
def save_lineup(match_id: str, payload: LineupRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    match = db.get(DekkaMatch, match_id)
    if not match:
        fail(404, "match_not_found")
    if match.host_id != user.id:
        fail(403, "match_host_required")
    if len({item.user_id for item in payload.players}) != len(payload.players):
        fail(422, "duplicate_lineup_player")
    members = {row.user_id for row in db.query(DekkaMatchPlayer).filter_by(match_id=match_id).all()}
    if any(item.user_id not in members for item in payload.players):
        fail(422, "lineup_players_must_be_match_members")
    db.query(MatchLineup).filter_by(match_id=match_id).delete(synchronize_session=False)
    lineup = [MatchLineup(match_id=match_id, **item.model_dump()) for item in payload.players]
    db.add_all(lineup)
    db.commit()
    return {"match_id": match_id, "players": len(lineup)}


@router.get("/matches/{match_id}/lineup")
@router.get("/lineups/{match_id}")
def get_lineup(match_id: str, db: Session = Depends(get_db)):
    if not db.get(DekkaMatch, match_id):
        fail(404, "match_not_found")
    return db.query(MatchLineup).filter_by(match_id=match_id).order_by(MatchLineup.jersey_number).all()


@router.post("/bookings/{booking_id}/ratings", status_code=201)
def rate_booking(booking_id: str, payload: RatingRequest, db: Session = Depends(get_db), user: User = Depends(current_user)):
    booking = get_booking(db, booking_id)
    if booking.user_id != user.id:
        fail(403, "forbidden")
    if booking.status != BookingStatus.completed or as_utc(booking.ends_at) > datetime.now(timezone.utc):
        fail(422, "booking_not_rateable")
    if db.query(BookingRating).filter_by(booking_id=booking.id, user_id=user.id).first():
        fail(409, "rating_exists")
    rating = BookingRating(booking_id=booking.id, user_id=user.id, **payload.model_dump())
    db.add(rating)
    db.commit()
    return rating


@router.get("/pitches/{pitch_id}/ratings")
def pitch_ratings(pitch_id: str, db: Session = Depends(get_db)):
    pitch = get_pitch(db, pitch_id)
    avg, count = db.query(func.avg(BookingRating.score), func.count(BookingRating.id)).join(PitchBooking).filter(PitchBooking.pitch_id == pitch.id).one()
    return {"pitch": pitch.slug, "average": round(float(avg), 2) if avg is not None else None, "count": count}


@router.get("/ratings")
def list_ratings(pitch_id: str | None = None, db: Session = Depends(get_db)):
    query = db.query(BookingRating)
    if pitch_id:
        pitch = get_pitch(db, pitch_id)
        query = query.join(PitchBooking).filter(PitchBooking.pitch_id == pitch.id)
    return query.order_by(BookingRating.created_at.desc()).limit(500).all()


@router.get("/league")
def list_leagues(db: Session = Depends(get_db)):
    return db.query(LeagueSeason).order_by(LeagueSeason.starts_at).all()


@router.post("/league", status_code=201)
def create_league(payload: LeagueRequest, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    if as_utc(payload.starts_at) <= datetime.now(timezone.utc):
        fail(422, "league_start_must_be_future")
    league = LeagueSeason(**payload.model_dump())
    db.add(league)
    db.commit()
    db.refresh(league)
    return league


@router.get("/league/{league_id}")
def league_detail(league_id: str, db: Session = Depends(get_db)):
    league = db.get(LeagueSeason, league_id)
    if not league:
        fail(404, "league_not_found")
    return league


@router.post("/league/{league_id}/register", status_code=201)
def register_league_team(league_id: str, payload: TeamRegistration, db: Session = Depends(get_db), user: User = Depends(current_user)):
    league = db.get(LeagueSeason, league_id)
    if not league:
        fail(404, "league_not_found")
    if league.status != LeagueStatus.open or as_utc(league.starts_at) <= datetime.now(timezone.utc):
        fail(409, "league_registration_closed")
    count = db.query(func.count(LeagueRegistration.id)).filter_by(league_id=league.id).scalar()
    if count >= league.max_teams:
        fail(409, "league_full")
    registration = LeagueRegistration(league_id=league.id, team_name=payload.team_name.strip(), captain_id=user.id)
    db.add(registration)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        fail(409, "team_name_already_registered")
    return registration


@router.get("/league/{league_id}/teams")
def league_teams(league_id: str, db: Session = Depends(get_db)):
    if not db.get(LeagueSeason, league_id):
        fail(404, "league_not_found")
    return db.query(LeagueRegistration).filter_by(league_id=league_id).order_by(LeagueRegistration.created_at).all()


@router.get("/notifications")
def list_notifications(db: Session = Depends(get_db), user: User = Depends(current_user)):
    return db.query(DekkaNotification).filter_by(user_id=user.id).order_by(DekkaNotification.created_at.desc()).limit(100).all()


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(notification_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    notification = db.get(DekkaNotification, notification_id)
    if not notification or notification.user_id != user.id:
        fail(404, "notification_not_found")
    notification.status = "read"
    db.commit()
    return {"message_key": "notification_marked_read"}


@router.get("/admin/reports")
@router.get("/admin/reports/summary")
def admin_report(db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    return {
        "users": db.query(func.count(User.id)).scalar(),
        "pitches": db.query(func.count(Pitch.id)).filter(Pitch.is_active.is_(True)).scalar(),
        "bookings": db.query(func.count(PitchBooking.id)).scalar(),
        "confirmed_bookings": db.query(func.count(PitchBooking.id)).filter(PitchBooking.status == BookingStatus.confirmed).scalar(),
        "paid_revenue_egp": float(db.query(func.coalesce(func.sum(Payment.amount), 0)).filter(Payment.status == PaymentStatus.paid).scalar()),
        "matches": db.query(func.count(DekkaMatch.id)).scalar(),
        "league_registrations": db.query(func.count(LeagueRegistration.id)).scalar(),
    }


@router.get("/admin/reports/bookings")
def booking_report(
    starts_after: datetime | None = None,
    ends_before: datetime | None = None,
    db: Session = Depends(get_db),
    _admin: User = Depends(require_roles("admin", "staff")),
):
    query = db.query(PitchBooking)
    if starts_after:
        query = query.filter(PitchBooking.starts_at >= as_utc(starts_after))
    if ends_before:
        query = query.filter(PitchBooking.starts_at < as_utc(ends_before))
    rows = query.order_by(PitchBooking.starts_at.desc()).limit(1000).all()
    return [{"booking_id": row.id, "pitch_id": row.pitch_id, "user_id": row.user_id, "starts_at": row.starts_at, "amount": float(row.amount), "status": row.status.value} for row in rows]
