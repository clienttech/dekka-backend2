"""Add an optional image URL to pitches."""
import sqlalchemy as sa
from alembic import op

revision = "0006_pitch_image_url"
down_revision = "0005_match_slots"
branch_labels = None
depends_on = None


def upgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("pitches")}
    if "image_url" not in columns:
        op.add_column("pitches", sa.Column("image_url", sa.String(length=500), nullable=True))


def downgrade():
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("pitches")}
    if "image_url" in columns:
        op.drop_column("pitches", "image_url")
