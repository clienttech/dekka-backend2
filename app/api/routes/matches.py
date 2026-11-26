from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.core.timeutils import as_utc
from app.db.session import get_db
from app.models import Booking, BookingStatus, Court, Facility, Match, MatchParticipant, MatchStatus, User
from app.schemas.api import MatchCreate, MatchOut
from app.services.notifications import manager

router = APIRouter(prefix="/matches", tags=["matches"])


@router.get("", response_model=list[MatchOut])
def list_matches(status: MatchStatus = MatchStatus.open, sport: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Match).filter(Match.status == status)
    if sport:
        query = query.join(Court).filter(Court.sport.ilike(sport))
    return query.order_by(Match.starts_at).all()


@router.post("", response_model=MatchOut, status_code=201)
def create_match(payload: MatchCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    court = db.get(Court, payload.court_id)
    facility = db.get(Facility, payload.facility_id)
    if not court or not court.is_active or not facility or not facility.is_active or court.facility_id != facility.id:
        raise HTTPException(422, "Court must belong to the selected active facility")
    if payload.max_players > court.capacity:
        raise HTTPException(422, "Match player limit cannot exceed court capacity")
    if payload.starts_at.tzinfo is None or payload.starts_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "Match start time must be timezone-aware and in the future")
    end_at = payload.starts_at + timedelta(minutes=payload.duration_minutes)
    local_start = payload.starts_at.astimezone(ZoneInfo(facility.timezone))
    local_end = end_at.astimezone(ZoneInfo(facility.timezone))
    opening = time.fromisoformat(facility.opening_time)
    closing = time.fromisoformat(facility.closing_time)
    if local_start.date() != local_end.date() or local_start.time().replace(tzinfo=None) < opening or local_end.time().replace(tzinfo=None) > closing:
        raise HTTPException(422, "Match is outside facility working hours")
    start_utc, end_utc = payload.starts_at.astimezone(timezone.utc), end_at.astimezone(timezone.utc)
    booked = db.query(Booking.id).filter(
        Booking.court_id == court.id, Booking.status == BookingStatus.confirmed,
        Booking.starts_at < end_utc, Booking.ends_at > start_utc,
    ).first()
    potential_matches = db.query(Match).filter(
        Match.court_id == court.id,
        Match.status.in_([MatchStatus.open, MatchStatus.full]),
        Match.starts_at < end_utc,
        Match.starts_at >= start_utc - timedelta(hours=8),
    ).all()
    existing_match = any(
        as_utc(candidate.starts_at) + timedelta(minutes=candidate.duration_minutes) > start_utc
        for candidate in potential_matches
    )
    if booked or existing_match:
        raise HTTPException(409, "Court is not available for the requested match time")
    match = Match(host_id=user.id, **payload.model_dump())
    db.add(match)
    db.flush()
    db.add(MatchParticipant(match_id=match.id, user_id=user.id))
    db.commit()
    db.refresh(match)
    return match


@router.get("/{match_id}", response_model=MatchOut)
def get_match(match_id: str, db: Session = Depends(get_db)):
    match = db.get(Match, match_id)
    if not match:
        raise HTTPException(404, "Match not found")
    return match


@router.get("/{match_id}/participants")
def list_participants(match_id: str, db: Session = Depends(get_db)):
    if not db.get(Match, match_id):
        raise HTTPException(404, "Match not found")
    rows = db.query(MatchParticipant, User).join(User, User.id == MatchParticipant.user_id).filter(MatchParticipant.match_id == match_id).order_by(MatchParticipant.joined_at).all()
    return [{"user_id": participant.user_id, "full_name": member.full_name, "joined_at": participant.joined_at} for participant, member in rows]


@router.post("/{match_id}/join")
async def join_match(match_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    match = db.query(Match).filter(Match.id == match_id).with_for_update().first()
    if not match:
        raise HTTPException(404, "Match not found")
    if match.status != MatchStatus.open or as_utc(match.starts_at) <= datetime.now(timezone.utc):
        raise HTTPException(409, "Match is not open for joining")
    existing = db.query(MatchParticipant).filter_by(match_id=match_id, user_id=user.id).first()
    if existing:
        raise HTTPException(409, "You have already joined this match")
    count = db.query(func.count(MatchParticipant.id)).filter_by(match_id=match_id).scalar()
    if count >= match.max_players:
        match.status = MatchStatus.full
        db.commit()
        raise HTTPException(409, "Match is full")
    db.add(MatchParticipant(match_id=match_id, user_id=user.id))
    if count + 1 >= match.max_players:
        match.status = MatchStatus.full
    db.commit()
    await manager.send_user(match.host_id, {"type": "match.player_joined", "match_id": match.id, "user_id": user.id})
    return {"message": "Joined match", "match_id": match.id}


@router.delete("/{match_id}/join")
def leave_match(match_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    match = db.get(Match, match_id)
    if not match:
        raise HTTPException(404, "Match not found")
    if match.host_id == user.id:
        raise HTTPException(422, "The host cannot leave; cancel the match instead")
    participant = db.query(MatchParticipant).filter_by(match_id=match_id, user_id=user.id).first()
    if not participant:
        raise HTTPException(404, "You have not joined this match")
    db.delete(participant)
    if match.status == MatchStatus.full:
        match.status = MatchStatus.open
    db.commit()
    return {"message": "Left match"}


@router.post("/{match_id}/cancel")
def cancel_match(match_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    match = db.get(Match, match_id)
    if not match:
        raise HTTPException(404, "Match not found")
    if match.host_id != user.id and user.role.value not in ("admin", "staff"):
        raise HTTPException(403, "Only the host or staff can cancel this match")
    if match.status in (MatchStatus.cancelled, MatchStatus.completed):
        raise HTTPException(409, "Match cannot be cancelled")
    match.status = MatchStatus.cancelled
    db.commit()
    return {"message": "Match cancelled"}
