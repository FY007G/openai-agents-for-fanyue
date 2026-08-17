"""add analyzed_at to behavior_events

Revision ID: g7h8i9j0k1l2
Revises: f6e5d4c3b2a1
Create Date: 2026-06-20
"""
from alembic import op
import sqlalchemy as sa

revision = "g7h8i9j0k1l2"
down_revision = "d7a8b9c0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "behavior_events",
        sa.Column("analyzed_at", sa.DateTime(), nullable=True, server_default=None),
    )


def downgrade() -> None:
    op.drop_column("behavior_events", "analyzed_at")
