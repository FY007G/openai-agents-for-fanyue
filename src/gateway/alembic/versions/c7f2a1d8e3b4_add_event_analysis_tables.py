"""add_event_analysis_tables

Revision ID: c7f2a1d8e3b4
Revises: b4e6d9592bf2
Create Date: 2026-06-18

Creates event_streams and action_logs tables for EventAnalysisAgent gateway persistence.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c7f2a1d8e3b4"
down_revision: Union[str, Sequence[str], None] = "b4e6d9592bf2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_streams",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("shop_name", sa.String(length=255), nullable=False),
        sa.Column("customer_id", sa.String(length=255), nullable=True),
        sa.Column("customer_email", sa.String(length=255), nullable=True),
        sa.Column("session_id", sa.String(length=255), nullable=True),
        sa.Column("stream_trigger", sa.String(length=100), nullable=True),
        sa.Column("events_json", sa.Text(), nullable=False),
        sa.Column("analysis_summary", sa.Text(), nullable=True),
        sa.Column("skipped_reason", sa.String(length=100), nullable=True),
        sa.Column("action_id", sa.String(length=36), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_es_shop_created", "event_streams", ["shop_name", "created_at"])

    op.create_table(
        "action_logs",
        sa.Column("action_id", sa.String(length=36), nullable=False),
        sa.Column("shop_name", sa.String(length=255), nullable=False),
        sa.Column("customer_id", sa.String(length=255), nullable=True),
        sa.Column("customer_email", sa.String(length=255), nullable=True),
        sa.Column("trigger_event_ids", sa.Text(), nullable=False),
        sa.Column("trigger_event_types", sa.Text(), nullable=False),
        sa.Column("action_type", sa.String(length=20), nullable=False),
        sa.Column("action_content", sa.Text(), nullable=False),
        sa.Column("risk_level", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("action_id"),
    )
    op.create_index("idx_al_shop_status", "action_logs", ["shop_name", "status"])
    op.create_index("idx_al_customer", "action_logs", ["customer_id", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_al_customer", table_name="action_logs")
    op.drop_index("idx_al_shop_status", table_name="action_logs")
    op.drop_table("action_logs")
    op.drop_index("idx_es_shop_created", table_name="event_streams")
    op.drop_table("event_streams")
