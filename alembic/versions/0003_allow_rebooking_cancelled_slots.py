"""Allow rebooking cancelled exact intervals."""
import sqlalchemy as sa
from alembic import op

revision = "0003_rebook_cancelled"
down_revision = "0002_booking_slots"
branch_labels = None
depends_on = None


def upgrade():
    constraints = sa.inspect(op.get_bind()).get_unique_constraints("bookings")
    if any(item.get("name") == "uq_booking_court_slot" for item in constraints):
        with op.batch_alter_table("bookings", recreate="auto") as batch_op:
            batch_op.drop_constraint("uq_booking_court_slot", type_="unique")


def downgrade():
    constraints = sa.inspect(op.get_bind()).get_unique_constraints("bookings")
    if not any(item.get("name") == "uq_booking_court_slot" for item in constraints):
        with op.batch_alter_table("bookings", recreate="auto") as batch_op:
            batch_op.create_unique_constraint("uq_booking_court_slot", ["court_id", "starts_at", "ends_at"])
