from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import current_user
from app.db.session import get_db
from app.models import User
from app.schemas.api import LoginRequest, RefreshRequest, TokenPair, UserCreate, UserOut, UserUpdate
from app.services.auth import login, logout, register, rotate_refresh

router = APIRouter(prefix="/auth", tags=["authentication"])


@router.post("/register", response_model=TokenPair, status_code=201)
def create_account(payload: UserCreate, db: Session = Depends(get_db)):
    result = register(db, payload.email, payload.full_name, payload.phone, payload.password)
    db.commit()
    result.pop("_refresh_record", None)
    return result


@router.post("/login", response_model=TokenPair)
def sign_in(payload: LoginRequest, db: Session = Depends(get_db)):
    result = login(db, payload.email, payload.password, payload.phone)
    db.commit()
    result.pop("_refresh_record", None)
    return result


@router.post("/refresh", response_model=TokenPair)
def refresh(payload: RefreshRequest, db: Session = Depends(get_db)):
    return rotate_refresh(db, payload.refresh_token)


@router.post("/logout")
def sign_out(payload: RefreshRequest, db: Session = Depends(get_db)):
    logout(db, payload.refresh_token)
    return {"message": "Logged out"}


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.patch("/me", response_model=UserOut)
def update_me(payload: UserUpdate, db: Session = Depends(get_db), user: User = Depends(current_user)):
    user.full_name = payload.full_name
    user.phone = payload.phone
    db.commit()
    db.refresh(user)
    return user
