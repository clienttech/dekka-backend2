from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.phones import canonical_phone, phone_variants
from app.core.security import hash_password, verify_password
from app.models import User, UserRole


def ensure_admin_user(db: Session) -> User:
    """Create the configured admin, or sync phone, role, and password onto the existing row.

    ADMIN_PHONE and ADMIN_PASSWORD are read at startup. A later change on the server
    has to update the stored hash; the login check never reads the environment again.
    """
    variants = phone_variants(settings.admin_phone)
    phone = canonical_phone(settings.admin_phone)
    digits = "".join(character for character in phone if character.isdigit())
    email = f"admin-{digits}@dekka.com"

    admin = db.query(User).filter(User.phone.in_(variants)).first() if variants else None
    if admin is None:
        admin = db.query(User).filter(User.email == email).first()
    if admin is None and settings.seed_admin_email:
        admin = db.query(User).filter(User.email == settings.seed_admin_email.lower()).first()

    if admin is None:
        admin = User(
            email=email,
            phone=phone,
            full_name="Dekka Administrator",
            password_hash=hash_password(settings.admin_password),
            role=UserRole.admin,
        )
        db.add(admin)
        db.flush()
        return admin

    admin.role = UserRole.admin
    admin.is_active = True
    if admin.phone != phone and not db.query(User).filter(User.phone == phone, User.id != admin.id).first():
        admin.phone = phone
    if not verify_password(settings.admin_password, admin.password_hash):
        admin.password_hash = hash_password(settings.admin_password)
    db.flush()
    return admin
