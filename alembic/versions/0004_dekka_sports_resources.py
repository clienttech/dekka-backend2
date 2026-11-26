"""Add Dekka pitches, payments, chat, lineups, leagues, notifications."""
from alembic import op

from app.models import Base

revision = "0004_dekka_resources"
down_revision = "0003_rebook_cancelled"
branch_labels = None
depends_on = None

NEW_TABLES = {
    "pitches", "pitch_bookings", "pitch_booking_slots", "payments",
    "dekka_matches", "dekka_match_players", "chat_messages",
    "booking_ratings", "match_lineups", "league_seasons",
    "league_registrations", "dekka_notifications",
}


def upgrade():
    selected = [table for table in Base.metadata.sorted_tables if table.name in NEW_TABLES]
    Base.metadata.create_all(bind=op.get_bind(), tables=selected, checkfirst=True)


def downgrade():
    selected = [Base.metadata.tables[name] for name in NEW_TABLES]
    Base.metadata.drop_all(bind=op.get_bind(), tables=selected, checkfirst=True)
