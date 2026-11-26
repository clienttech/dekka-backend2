"""Add unique half-hour reservation slots for atomic overlap prevention."""
from alembic import op

from app.models import BookingSlot

revision = "0002_booking_slots"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade():
    BookingSlot.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade():
    BookingSlot.__table__.drop(bind=op.get_bind(), checkfirst=True)
