from datetime import datetime, timedelta, timezone
import uuid

from fastapi import HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.phones import canonical_phone, phone_variants
from app.core.security import (
    create_access_token, hash_refresh_token, hash_password, new_refresh_token,
    verify_password,
)
from app.models import RefreshToken, User, UserRole


def issue_pair(db: Session, user: User, family_id: str | None = None) -> dict:
    raw_refresh = new_refresh_token()
    record = RefreshToken(
        user_id=user.id,
        token_hash=hash_refresh_token(raw_refresh),
        family_id=family_id or str(uuid.uuid4()),
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days),
    )
    db.add(record)
    db.flush()
    return {
        "access_token": create_access_token(user.id, user.role.value),
        "refresh_token": raw_refresh,
        "expires_in": settings.access_token_minutes * 60,
        "user": user,
        "_refresh_record": record,
    }


def register(db: Session, email: str | None, full_name: str, phone: str | None, password: str) -> dict:
    email = email.lower() if email else None
    phone = canonical_phone(phone) if phone else None
    if email and db.query(User).filter(User.email == email).first():
        raise HTTPException(409, "An account with this email already exists")
    variants = phone_variants(phone)
    if variants and db.query(User).filter(User.phone.in_(variants)).first():
        raise HTTPException(409, "An account with this phone already exists")
    if not email:
        digits = "".join(character for character in (phone or "") if character.isdigit())
        email = f"phone-{digits}@dekka.com"
    user = User(email=email, full_name=full_name.strip(), phone=phone, password_hash=hash_password(password))
    db.add(user)
    db.flush()
    return issue_pair(db, user)


def login(db: Session, email: str | None, password: str, phone: str | None = None) -> dict:
    query = db.query(User)
    if email:
        user = query.filter(User.email == email.lower()).first()
    else:
        variants = phone_variants(phone)
        user = query.filter(User.phone.in_(variants)).first() if variants else None
    if user is None or not verify_password(password, user.password_hash) or not user.is_active:
        raise HTTPException(401, "Incorrect email or password")
    return issue_pair(db, user)


def rotate_refresh(db: Session, raw_token: str) -> dict:
    digest = hash_refresh_token(raw_token)
    record = db.query(RefreshToken).filter(RefreshToken.token_hash == digest).with_for_update().first()
    if record is None:
        raise HTTPException(401, "Invalid refresh token")
    now = datetime.now(timezone.utc)
    expires = record.expires_at.replace(tzinfo=timezone.utc) if record.expires_at.tzinfo is None else record.expires_at
    if record.revoked_at is not None:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == record.family_id).values(revoked_at=now))
        db.commit()
        raise HTTPException(401, "Refresh token reuse detected; token family revoked")
    if expires <= now:
        record.revoked_at = now
        db.commit()
        raise HTTPException(401, "Refresh token expired")
    user = db.get(User, record.user_id)
    if user is None or not user.is_active:
        raise HTTPException(401, "Account unavailable")
    revoked = db.execute(
        update(RefreshToken)
        .where(RefreshToken.id == record.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    if revoked.rowcount != 1:
        db.execute(update(RefreshToken).where(RefreshToken.family_id == record.family_id).values(revoked_at=now))
        db.commit()
        raise HTTPException(401, "Refresh token reuse detected; token family revoked")
    record.revoked_at = now
    pair = issue_pair(db, user, record.family_id)
    record.replaced_by_id = pair["_refresh_record"].id
    db.commit()
    pair.pop("_refresh_record")
    return pair


def logout(db: Session, raw_token: str):
    record = db.query(RefreshToken).filter(RefreshToken.token_hash == hash_refresh_token(raw_token)).first()
    if record and record.revoked_at is None:
        record.revoked_at = datetime.now(timezone.utc)
        db.commit()
