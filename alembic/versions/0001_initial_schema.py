"""Create Dekka booking schema.

Revision ID: 0001_initial
"""
from alembic import op

from app.models import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    legacy_names = {
        "users", "refresh_tokens", "facilities", "courts", "bookings",
        "idempotency_records", "matches", "match_participants", "ratings",
        "leagues", "league_teams", "league_memberships",
    }
    tables = [table for table in Base.metadata.sorted_tables if table.name in legacy_names]
    Base.metadata.create_all(bind=op.get_bind(), tables=tables)


def downgrade():
    Base.metadata.drop_all(bind=op.get_bind())
