from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Booking, ChatMessage, Match, MatchParticipant, Pitch, User


def _text(value) -> str:
    return value.value if hasattr(value, "value") else str(value)


def _pitches(db: Session, pitch_ids: set[str]) -> dict[str, Pitch]:
    if not pitch_ids:
        return {}
    return {pitch.id: pitch for pitch in db.query(Pitch).filter(Pitch.id.in_(pitch_ids)).all()}


def _names(db: Session, user_ids: set[str]) -> dict[str, str]:
    if not user_ids:
        return {}
    return {user.id: user.full_name for user in db.query(User).filter(User.id.in_(user_ids)).all()}


def present_booking(db: Session, booking: Booking) -> dict:
    return present_bookings(db, [booking])[0]


def present_bookings(db: Session, bookings: list[Booking]) -> list[dict]:
    pitches = _pitches(db, {booking.pitch_id for booking in bookings if booking.pitch_id})
    rows = []
    for booking in bookings:
        pitch = pitches.get(booking.pitch_id)
        rows.append({
            "id": booking.id,
            "user_id": booking.user_id,
            "pitch_id": booking.pitch_id,
            "pitch_name": pitch.name if pitch else "",
            "pitch_slug": pitch.slug if pitch else "",
            "pitch_image_url": pitch.image_url if pitch else None,
            "starts_at": booking.starts_at,
            "ends_at": booking.ends_at,
            "amount": float(booking.amount or 0),
            "status": _text(booking.status),
            "created_at": booking.created_at,
        })
    return rows


def present_match(db: Session, match: Match) -> dict:
    return present_matches(db, [match])[0]


def present_matches(db: Session, matches: list[Match]) -> list[dict]:
    if not matches:
        return []
    pitches = _pitches(db, {match.pitch_id for match in matches if match.pitch_id})
    names = _names(db, {match.host_id for match in matches})
    counts = dict(
        db.query(MatchParticipant.match_id, func.count(MatchParticipant.id))
        .filter(MatchParticipant.match_id.in_([match.id for match in matches]))
        .group_by(MatchParticipant.match_id)
        .all()
    )
    rows = []
    for match in matches:
        pitch = pitches.get(match.pitch_id)
        rows.append({
            "id": match.id,
            "pitch_id": match.pitch_id,
            "pitch_name": pitch.name if pitch else "",
            "pitch_slug": pitch.slug if pitch else "",
            "pitch_image_url": pitch.image_url if pitch else None,
            "host_id": match.host_id,
            "host_name": names.get(match.host_id, ""),
            "player_count": int(counts.get(match.id, 0)),
            "starts_at": match.starts_at,
            "duration_minutes": match.duration_minutes,
            "max_players": match.max_players,
            "status": _text(match.status),
            "description": match.description,
        })
    return rows


def present_chat(db: Session, messages: list[ChatMessage]) -> list[dict]:
    names = _names(db, {message.sender_id for message in messages})
    return [
        {
            "id": message.id,
            "match_id": message.match_id,
            "sender_id": message.sender_id,
            "sender_name": names.get(message.sender_id, ""),
            "body": message.body,
            "created_at": message.created_at,
        }
        for message in messages
    ]
