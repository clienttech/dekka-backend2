from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.security import hash_password
from app.models import Base, Booking, BookingSlot, BookingStatus, Court, Facility, RefreshToken, User, UserRole
from app.services.admin_account import ensure_admin_user
from app.services.auth import issue_pair, login, rotate_refresh
from app.services.bookings import cancel_booking, create_booking


@pytest.fixture
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    session = factory()
    user = User(email="player@example.com", full_name="Test Player", password_hash=hash_password("password-123"), role=UserRole.customer)
    facility = Facility(name="Test Center", address="1 Main St", city="Cairo", timezone="UTC", opening_time="06:00", closing_time="23:00")
    session.add_all([user, facility])
    session.flush()
    court = Court(facility_id=facility.id, name="Court A", sport="tennis", capacity=4, price_per_hour=120)
    session.add(court)
    session.commit()
    yield session, user, facility, court
    session.close()
    Base.metadata.drop_all(engine)
    engine.dispose()


def future_slot(hours=48, minutes=0):
    start = datetime.now(timezone.utc) + timedelta(hours=hours)
    start = start.replace(minute=minutes, second=0, microsecond=0)
    return start, start + timedelta(hours=1)


def test_booking_uses_server_price_and_replays_idempotency(db):
    session, user, _, court = db
    start, end = future_slot()
    result, replayed = create_booking(session, user, court.id, start, end, "request-1")
    assert replayed is False
    assert result["total_price"] == 120
    repeated, replayed = create_booking(session, user, court.id, start, end, "request-1")
    assert replayed is True
    assert repeated["id"] == result["id"]
    assert session.query(Booking).count() == 1


def test_booking_rejects_overlapping_interval(db):
    session, user, _, court = db
    start, end = future_slot()
    create_booking(session, user, court.id, start, end, None)
    with pytest.raises(HTTPException) as exc:
        create_booking(session, user, court.id, start + timedelta(minutes=30), end + timedelta(minutes=30), None)
    assert exc.value.status_code == 409


def test_booking_rejects_outside_working_hours(db):
    session, user, _, court = db
    start = datetime.now(timezone.utc).replace(hour=23, minute=0, second=0, microsecond=0) + timedelta(days=2)
    with pytest.raises(HTTPException) as exc:
        create_booking(session, user, court.id, start, start + timedelta(hours=1), None)
    assert exc.value.status_code == 422


def test_cancellation_releases_all_reserved_slots(db):
    session, user, _, court = db
    start, end = future_slot()
    result, _ = create_booking(session, user, court.id, start, end, None)
    booking = session.get(Booking, result["id"])
    assert session.query(BookingSlot).filter_by(booking_id=booking.id).count() == 2
    cancel_booking(session, booking, user, "Changed plans")
    assert booking.status == BookingStatus.cancelled
    assert session.query(BookingSlot).filter_by(booking_id=booking.id).count() == 0
    replacement, _ = create_booking(session, user, court.id, start, end, None)
    assert replacement["id"] != booking.id


def test_idempotency_key_cannot_be_reused_for_another_request(db):
    session, user, _, court = db
    start, end = future_slot()
    create_booking(session, user, court.id, start, end, "same-key")
    with pytest.raises(HTTPException) as exc:
        create_booking(session, user, court.id, start + timedelta(days=1), end + timedelta(days=1), "same-key")
    assert exc.value.status_code == 409


def test_reused_refresh_token_revokes_token_family(db):
    session, user, _, _ = db
    pair = issue_pair(session, user)
    old_token = pair["refresh_token"]
    session.commit()
    replacement = rotate_refresh(session, old_token)
    assert replacement["refresh_token"] != old_token
    with pytest.raises(HTTPException) as exc:
        rotate_refresh(session, old_token)
    assert exc.value.status_code == 401
    current_hash = __import__("hashlib").sha256(replacement["refresh_token"].encode()).hexdigest()
    replacement_row = session.query(RefreshToken).filter_by(token_hash=current_hash).one()
    assert replacement_row.revoked_at is not None


def test_login_accepts_local_and_international_phone(db):
    session, user, _, _ = db
    user.phone = "01001112223"
    session.commit()
    logged = login(session, None, "password-123", "+201001112223")
    assert logged["user"].id == user.id


def test_ensure_admin_syncs_password_for_existing_phone(db, monkeypatch):
    session, user, _, _ = db
    user.phone = "01001112223"
    user.role = UserRole.customer
    user.password_hash = hash_password("old-password")
    session.commit()
    monkeypatch.setattr(settings, "admin_phone", "+201001112223")
    monkeypatch.setattr(settings, "admin_password", "new-password-1")
    admin = ensure_admin_user(session)
    session.commit()
    assert admin.id == user.id
    assert admin.role == UserRole.admin
    logged = login(session, None, "new-password-1", "01001112223")
    assert logged["user"].id == user.id
