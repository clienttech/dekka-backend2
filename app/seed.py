from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import hash_password
from app.db.session import SessionLocal, engine
from app.models import Base, Booking, BookingSlot, BookingStatus, Match, MatchStatus, Pitch, User, UserRole
from app.services.admin_account import ensure_admin_user


def seed_demo_users(db: Session):
    payload = [
        {"email": "player1@dekka.test", "phone": "+201111111111", "full_name": "Ahmed Hassan", "password": "Test123!"},
        {"email": "player2@dekka.test", "phone": "+201111111112", "full_name": "Mohamed Ali", "password": "Test123!"},
        {"email": "player3@dekka.test", "phone": "+201111111113", "full_name": "Youssef Samir", "password": "Test123!"},
        {"email": "player4@dekka.test", "phone": "+201111111114", "full_name": "Karim Nabil", "password": "Test123!"},
    ]
    created = []
    for row in payload:
        user = db.query(User).filter_by(email=row["email"]).first()
        if not user:
            user = User(
                email=row["email"],
                phone=row["phone"],
                full_name=row["full_name"],
                password_hash=hash_password(row["password"]),
                role=UserRole.customer,
            )
            db.add(user)
            db.flush()
        created.append(user)
    return created


def seed_demo_pitches(db: Session):
    pitches = []
    for slug, size, price, name in (("pitch_5", 5, 400, "Pitch 5-a-side"), ("pitch_7", 7, 650, "Pitch 7-a-side")):
        pitch = db.query(Pitch).filter_by(slug=slug).first()
        if not pitch:
            pitch = Pitch(
                slug=slug,
                name=name,
                size=size,
                price_per_hour=price,
                opening_time="08:00",
                closing_time="23:00",
                timezone="Africa/Cairo",
                image_url=None,
            )
            db.add(pitch)
            db.flush()
        pitches.append(pitch)
    return pitches


def seed_demo_bookings(db: Session, pitches, users):
    now = datetime.now(timezone.utc)
    future_start = now + timedelta(days=1, hours=3)
    future_start = future_start.replace(minute=0, second=0, microsecond=0)
    future_end = future_start + timedelta(hours=1)

    for idx, member in enumerate(users[:2]):
        booking = db.query(Booking).filter_by(user_id=member.id, pitch_id=pitches[0].id, starts_at=future_start).first()
        if not booking:
            booking = Booking(
                user_id=member.id,
                pitch_id=pitches[0].id,
                starts_at=future_start,
                ends_at=future_end,
                amount=400.0,
                status=BookingStatus.confirmed,
            )
            db.add(booking)
            db.flush()
        slot_start = future_start + timedelta(minutes=idx * 30)
        if not db.query(BookingSlot).filter_by(booking_id=booking.id, pitch_id=pitches[0].id, slot_start=slot_start).first():
            db.add(BookingSlot(booking_id=booking.id, pitch_id=pitches[0].id, slot_start=slot_start))

    past_start = now - timedelta(days=2, hours=1)
    past_end = past_start + timedelta(hours=1)
    old_booking = db.query(Booking).filter_by(user_id=users[2].id, pitch_id=pitches[1].id, starts_at=past_start).first()
    if not old_booking:
        old_booking = Booking(
            user_id=users[2].id,
            pitch_id=pitches[1].id,
            starts_at=past_start,
            ends_at=past_end,
            amount=650.0,
            status=BookingStatus.completed,
        )
        db.add(old_booking)
        db.flush()
    if not db.query(BookingSlot).filter_by(booking_id=old_booking.id, pitch_id=pitches[1].id, slot_start=past_start).first():
        db.add(BookingSlot(booking_id=old_booking.id, pitch_id=pitches[1].id, slot_start=past_start))


def seed_demo_match(db: Session, pitches, users):
    match_start = datetime.now(timezone.utc) + timedelta(days=2, hours=5)
    match_start = match_start.replace(minute=0, second=0, microsecond=0)
    match = db.query(Match).filter_by(host_id=users[0].id, pitch_id=pitches[0].id, starts_at=match_start).first()
    if not match:
        match = Match(
            pitch_id=pitches[0].id,
            host_id=users[0].id,
            starts_at=match_start,
            duration_minutes=90,
            max_players=6,
            status=MatchStatus.open,
            description="Open 5-a-side match for UI testing",
        )
        db.add(match)
        db.flush()

    for player in users[:3]:
        from app.models import MatchParticipant
        exists = db.query(MatchParticipant).filter_by(match_id=match.id, user_id=player.id).first()
        if not exists:
            db.add(MatchParticipant(match_id=match.id, user_id=player.id))


def seed():
    Base.metadata.create_all(bind=engine)
    db: Session = SessionLocal()
    try:
        ensure_admin_user(db)

        for slug, size, price in (("pitch_5", 5, 400), ("pitch_7", 7, 650)):
            if not db.query(Pitch).filter_by(slug=slug).first():
                db.add(Pitch(
                    slug=slug,
                    name=f"Pitch {size}-a-side",
                    size=size,
                    price_per_hour=price,
                    opening_time="08:00",
                    closing_time="23:00",
                    timezone="Africa/Cairo",
                    image_url=None,
                ))

        users = seed_demo_users(db)
        pitches = seed_demo_pitches(db)
        seed_demo_bookings(db, pitches, users)
        seed_demo_match(db, pitches, users)
        db.commit()
        print(f"Seeded admin {settings.admin_phone} and demo UI data.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
