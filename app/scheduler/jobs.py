import asyncio
from datetime import datetime, timezone
from sqlalchemy import update

from app.core.timeutils import as_utc
from app.db.session import SessionLocal
from app.models import Booking, BookingStatus, DekkaMatch, Match, MatchStatus, PitchBooking


async def scheduler_loop(stop: asyncio.Event):
    while not stop.is_set():
        db = SessionLocal()
        try:
            now = datetime.now(timezone.utc)
            db.execute(update(Booking).where(Booking.status == BookingStatus.confirmed, Booking.ends_at <= now).values(status=BookingStatus.completed))
            db.execute(update(PitchBooking).where(PitchBooking.status == BookingStatus.confirmed, PitchBooking.ends_at <= now).values(status=BookingStatus.completed))
            matches = db.query(Match).filter(
                Match.status.in_([MatchStatus.open, MatchStatus.full]),
                Match.starts_at <= now,
            ).all()
            for match in matches:
                if as_utc(match.starts_at).timestamp() + match.duration_minutes * 60 <= now.timestamp():
                    match.status = MatchStatus.completed
            dekka_matches = db.query(DekkaMatch).filter(
                DekkaMatch.status.in_([MatchStatus.open, MatchStatus.full]),
                DekkaMatch.starts_at <= now,
            ).all()
            for match in dekka_matches:
                if as_utc(match.starts_at).timestamp() + match.duration_minutes * 60 <= now.timestamp():
                    match.status = MatchStatus.completed
            db.commit()
        except Exception:
            db.rollback()
        finally:
            db.close()
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except asyncio.TimeoutError:
            pass
