"""Use one unique pitch slot ledger for bookings and matches."""
import sqlalchemy as sa
from alembic import op

revision = "0005_match_slots"
down_revision = "0004_dekka_resources"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "pitch_booking_slots" not in tables:
        if "booking_slots" in tables:
            columns = {column["name"] for column in inspector.get_columns("booking_slots")}
            if "match_id" not in columns:
                raise RuntimeError("booking_slots exists without the required match_id column")
            return
        raise RuntimeError("Neither pitch_booking_slots nor booking_slots exists")
    columns = {column["name"]: column for column in inspector.get_columns("pitch_booking_slots")}
    if "match_id" not in columns:
        with op.batch_alter_table("pitch_booking_slots", recreate="auto") as batch:
            batch.alter_column("booking_id", existing_type=sa.String(length=36), nullable=True)
            batch.add_column(sa.Column("match_id", sa.String(length=36), nullable=True))
            batch.create_foreign_key("fk_pitch_slot_match", "dekka_matches", ["match_id"], ["id"], ondelete="CASCADE")
            batch.create_index("ix_pitch_booking_slots_match_id", ["match_id"])
            batch.create_check_constraint(
                "ck_pitch_slot_owner",
                "(booking_id IS NOT NULL AND match_id IS NULL) OR (booking_id IS NULL AND match_id IS NOT NULL)",
            )


def downgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("pitch_booking_slots")}
    if "match_id" in columns:
        with op.batch_alter_table("pitch_booking_slots", recreate="auto") as batch:
            batch.drop_constraint("ck_pitch_slot_owner", type_="check")
            batch.drop_index("ix_pitch_booking_slots_match_id")
            batch.drop_constraint("fk_pitch_slot_match", type_="foreignkey")
            batch.drop_column("match_id")
            batch.alter_column("booking_id", existing_type=sa.String(length=36), nullable=False)
