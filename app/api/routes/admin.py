from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.deps import require_roles
from app.db.session import get_db
from app.models import User, UserRole
from app.schemas.api import UserOut

router = APIRouter(prefix="/admin", tags=["administration"])


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _admin: User = Depends(require_roles("admin"))):
    return db.query(User).order_by(User.created_at.desc()).limit(500).all()


@router.patch("/users/{user_id}/role", response_model=UserOut)
def set_user_role(user_id: str, role: UserRole, db: Session = Depends(get_db), admin: User = Depends(require_roles("admin"))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id and role != UserRole.admin:
        raise HTTPException(422, "You cannot remove your own administrator role")
    user.role = role
    db.commit()
    db.refresh(user)
    return user


@router.patch("/users/{user_id}/active", response_model=UserOut)
def set_user_active(user_id: str, active: bool, db: Session = Depends(get_db), admin: User = Depends(require_roles("admin"))):
    user = db.get(User, user_id)
    if not user:
        raise HTTPException(404, "User not found")
    if user.id == admin.id and not active:
        raise HTTPException(422, "You cannot deactivate your own account")
    user.is_active = active
    db.commit()
    db.refresh(user)
    return user
