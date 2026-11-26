from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import current_user, require_roles
from app.db.session import get_db
from app.models import Court, Facility, User
from app.schemas.api import CourtCreate, CourtOut, CourtUpdate, FacilityCreate, FacilityOut, FacilityUpdate

router = APIRouter(tags=["facilities"])


@router.get("/facilities", response_model=list[FacilityOut])
def list_facilities(city: str | None = None, db: Session = Depends(get_db)):
    query = db.query(Facility).filter(Facility.is_active.is_(True))
    if city:
        query = query.filter(Facility.city.ilike(f"%{city}%"))
    return query.order_by(Facility.name).all()


@router.post("/facilities", response_model=FacilityOut, status_code=201)
def create_facility(payload: FacilityCreate, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    facility = Facility(**payload.model_dump())
    db.add(facility)
    db.commit()
    db.refresh(facility)
    return facility


@router.get("/facilities/{facility_id}", response_model=FacilityOut)
def get_facility(facility_id: str, db: Session = Depends(get_db)):
    facility = db.get(Facility, facility_id)
    if not facility or not facility.is_active:
        raise HTTPException(404, "Facility not found")
    return facility


@router.patch("/facilities/{facility_id}", response_model=FacilityOut)
def update_facility(facility_id: str, payload: FacilityUpdate, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    facility = db.get(Facility, facility_id)
    if not facility:
        raise HTTPException(404, "Facility not found")
    changes = payload.model_dump(exclude_unset=True)
    if any(changes.get(field) is None for field in ("name", "address", "city", "timezone", "opening_time", "closing_time") if field in changes):
        raise HTTPException(422, "Required facility fields cannot be null")
    values = {
        "name": facility.name, "description": facility.description, "address": facility.address,
        "city": facility.city, "phone": facility.phone, "timezone": facility.timezone,
        "opening_time": facility.opening_time, "closing_time": facility.closing_time,
    }
    values.update(changes)
    try:
        FacilityCreate.model_validate(values)
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    for field, value in changes.items():
        setattr(facility, field, value)
    db.commit()
    db.refresh(facility)
    return facility


@router.delete("/facilities/{facility_id}")
def deactivate_facility(facility_id: str, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    facility = db.get(Facility, facility_id)
    if not facility:
        raise HTTPException(404, "Facility not found")
    facility.is_active = False
    db.commit()
    return {"message": "Facility deactivated"}


@router.get("/facilities/{facility_id}/courts", response_model=list[CourtOut])
def list_courts(facility_id: str, sport: str | None = None, db: Session = Depends(get_db)):
    facility = db.get(Facility, facility_id)
    if not facility or not facility.is_active:
        raise HTTPException(404, "Facility not found")
    query = db.query(Court).filter(Court.facility_id == facility_id, Court.is_active.is_(True))
    if sport:
        query = query.filter(Court.sport.ilike(sport))
    return query.order_by(Court.name).all()


@router.post("/facilities/{facility_id}/courts", response_model=CourtOut, status_code=201)
def create_court(facility_id: str, payload: CourtCreate, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    facility = db.get(Facility, facility_id)
    if not facility or not facility.is_active:
        raise HTTPException(404, "Facility not found")
    court = Court(facility_id=facility_id, **payload.model_dump())
    db.add(court)
    db.commit()
    db.refresh(court)
    return court


@router.get("/courts/{court_id}", response_model=CourtOut)
def get_court(court_id: str, db: Session = Depends(get_db)):
    court = db.get(Court, court_id)
    if not court or not court.is_active:
        raise HTTPException(404, "Court not found")
    facility = db.get(Facility, court.facility_id)
    if not facility or not facility.is_active:
        raise HTTPException(404, "Court not found")
    return court


@router.patch("/courts/{court_id}", response_model=CourtOut)
def update_court(court_id: str, payload: CourtUpdate, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    court = db.get(Court, court_id)
    if not court:
        raise HTTPException(404, "Court not found")
    changes = payload.model_dump(exclude_unset=True)
    if any(changes.get(field) is None for field in ("name", "sport", "capacity", "price_per_hour", "is_indoor") if field in changes):
        raise HTTPException(422, "Required court fields cannot be null")
    for field, value in changes.items():
        setattr(court, field, value)
    db.commit()
    db.refresh(court)
    return court


@router.delete("/courts/{court_id}")
def deactivate_court(court_id: str, db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin", "staff"))):
    court = db.get(Court, court_id)
    if not court:
        raise HTTPException(404, "Court not found")
    court.is_active = False
    db.commit()
    return {"message": "Court deactivated"}
