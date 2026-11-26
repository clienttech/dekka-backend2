from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import current_user, require_roles
from app.core.timeutils import as_utc
from app.db.session import get_db
from app.models import League, LeagueMembership, LeagueStatus, LeagueTeam, User
from app.schemas.api import LeagueCreate, LeagueOut, TeamCreate, TeamOut

router = APIRouter(prefix="/leagues", tags=["leagues"])


@router.get("", response_model=list[LeagueOut])
def list_leagues(status: LeagueStatus | None = None, db: Session = Depends(get_db)):
    query = db.query(League)
    if status:
        query = query.filter(League.status == status)
    return query.order_by(League.starts_at).all()


@router.post("", response_model=LeagueOut, status_code=201)
def create_league(payload: LeagueCreate, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    if payload.starts_at <= datetime.now(timezone.utc):
        raise HTTPException(422, "League start time must be in the future")
    league = League(**payload.model_dump(), status=LeagueStatus.open)
    db.add(league)
    db.commit()
    db.refresh(league)
    return league


@router.get("/{league_id}", response_model=LeagueOut)
def get_league(league_id: str, db: Session = Depends(get_db)):
    league = db.get(League, league_id)
    if not league:
        raise HTTPException(404, "League not found")
    return league


@router.post("/{league_id}/teams", response_model=TeamOut, status_code=201)
def create_team(league_id: str, payload: TeamCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    league = db.get(League, league_id)
    if not league:
        raise HTTPException(404, "League not found")
    if league.status != LeagueStatus.open or as_utc(league.starts_at) <= datetime.now(timezone.utc):
        raise HTTPException(409, "League registration is closed")
    team_count = db.query(func.count(LeagueTeam.id)).filter(LeagueTeam.league_id == league_id).scalar()
    if team_count >= league.max_teams:
        raise HTTPException(409, "League has reached its team limit")
    team = LeagueTeam(league_id=league_id, name=payload.name.strip(), captain_id=user.id)
    db.add(team)
    db.flush()
    db.add(LeagueMembership(team_id=team.id, user_id=user.id))
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "Team name already exists in this league")
    db.refresh(team)
    return team


@router.get("/{league_id}/teams", response_model=list[TeamOut])
def list_teams(league_id: str, db: Session = Depends(get_db)):
    if not db.get(League, league_id):
        raise HTTPException(404, "League not found")
    return db.query(LeagueTeam).filter(LeagueTeam.league_id == league_id).order_by(LeagueTeam.name).all()


@router.post("/{league_id}/teams/{team_id}/join")
def join_team(league_id: str, team_id: str, db: Session = Depends(get_db), user: User = Depends(current_user)):
    league, team = db.get(League, league_id), db.get(LeagueTeam, team_id)
    if not league or not team or team.league_id != league_id:
        raise HTTPException(404, "League or team not found")
    if league.status != LeagueStatus.open:
        raise HTTPException(409, "League registration is closed")
    if db.query(LeagueMembership).filter_by(team_id=team_id, user_id=user.id).first():
        raise HTTPException(409, "Already a team member")
    db.add(LeagueMembership(team_id=team_id, user_id=user.id))
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(409, "Unable to join team")
    return {"message": "Joined team"}


@router.post("/{league_id}/status/{status}", response_model=LeagueOut)
def set_league_status(league_id: str, status: LeagueStatus, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    league = db.get(League, league_id)
    if not league:
        raise HTTPException(404, "League not found")
    league.status = status
    db.commit()
    db.refresh(league)
    return league
