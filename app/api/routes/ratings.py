from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.session import get_db
from app.models import Booking, BookingStatus, Court, Facility, Rating, User
from app.schemas.api import RatingCreate, RatingOut

router = APIRouter(tags=["ratings"])


@router.post("/bookings/{booking_id}/rating", response_model=RatingOut, status_code=201)
def rate_booking(booking_id: str, payload: RatingCreate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    booking = db.get(Booking, booking_id)
    if not booking:
        raise HTTPException(404, "Booking not found")
    if booking.user_id != user.id:
        raise HTTPException(403, "Only the booking owner can rate it")
    if booking.status != BookingStatus.completed:
        raise HTTPException(422, "Only completed bookings can be rated")
    if db.query(Rating).filter_by(booking_id=booking_id, user_id=user.id).first():
        raise HTTPException(409, "You have already rated this booking")
    rating = Rating(booking_id=booking_id, user_id=user.id, **payload.model_dump())
    db.add(rating)
    db.commit()
    db.refresh(rating)
    return rating


@router.get("/facilities/{facility_id}/ratings")
def facility_ratings(facility_id: str, db: Session = Depends(get_db)):
    if not db.get(Facility, facility_id):
        raise HTTPException(404, "Facility not found")
    query = db.query(func.avg(Rating.score), func.count(Rating.id)).join(Booking, Rating.booking_id == Booking.id).join(Court, Booking.court_id == Court.id).filter(Court.facility_id == facility_id)
    average, count = query.one()
    return {"facility_id": facility_id, "average_score": round(float(average), 2) if average is not None else None, "rating_count": count}


@router.get("/bookings/{booking_id}/rating", response_model=list[RatingOut])
def booking_ratings(booking_id: str, db: Session = Depends(get_db)):
    return db.query(Rating).filter(Rating.booking_id == booking_id).all()
