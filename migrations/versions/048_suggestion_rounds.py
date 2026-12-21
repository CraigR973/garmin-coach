"""Owner-only proposal history, replay keys and start reservations."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql as pg

revision = "048"
down_revision = "047"
branch_labels = None
depends_on = None
RLS_TABLES = ("suggestion_rounds",)


def upgrade() -> None:
    op.create_table(
        "suggestion_rounds",
        sa.Column("id", pg.UUID(), primary_key=True),
        sa.Column(
            "item_id",
            pg.UUID(),
            sa.ForeignKey("coach.improvement_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            pg.UUID(),
            sa.ForeignKey("coach.profiles.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("request_id", pg.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("private", pg.JSONB()),
        sa.Column("intent", sa.String(40)),
        sa.Column("created_utc", sa.DateTime(), nullable=False),
        sa.Column("started_utc", sa.DateTime()),
        sa.Column("answered_utc", sa.DateTime()),
        sa.UniqueConstraint("user_id", "request_id", name="uq_suggestion_request"),
        sa.UniqueConstraint("item_id", "version", name="uq_suggestion_version"),
        schema="coach",
    )
    op.create_index(
        "ix_suggestion_dispatch",
        "suggestion_rounds",
        ["status", "created_utc"],
        schema="coach",
    )
    op.execute("ALTER TABLE coach.suggestion_rounds ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_table("suggestion_rounds", schema="coach")
