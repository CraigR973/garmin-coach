"""What's changed: when a queue item's change shipped, and when Mark was told (Batch 393).

Revision ID: 047
Revises: 046
Create Date: 2026-12-09

G14 stage 5 (Decision #529): Mark hears about every change. An item that moves to
``shipped`` becomes an entry on his What's changed page from ``shipped_utc``; a change
he would notice is pushed to him at once and the technical ones once a week, and
``notified_utc`` records that he was told, so nothing is pushed twice. Items shipped
before this migration keep both empty and are not listed: they were told some other
way. Two nullable columns on a small table; no data changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "047"
down_revision: str | None = "046"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "improvement_items",
        sa.Column("shipped_utc", sa.DateTime(), nullable=True),
        schema="coach",
    )
    op.add_column(
        "improvement_items",
        sa.Column("notified_utc", sa.DateTime(), nullable=True),
        schema="coach",
    )
    op.create_index(
        "ix_improvement_items_shipped",
        "improvement_items",
        ["shipped_utc"],
        schema="coach",
    )


def downgrade() -> None:
    op.drop_index("ix_improvement_items_shipped", table_name="improvement_items", schema="coach")
    op.drop_column("improvement_items", "notified_utc", schema="coach")
    op.drop_column("improvement_items", "shipped_utc", schema="coach")
