"""add_chat_messages_table

Revision ID: b4e6d9592bf2
Revises:
Create Date: 2026-06-17 18:43:47.434287

Only creates the chat_messages table. shops and chatbot_settings already exist.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b4e6d9592bf2"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chat_messages",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("shop_name", sa.String(length=255), nullable=False),
        sa.Column("session_id", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("agent_name", sa.String(length=100), nullable=True),
        sa.Column("tool_name", sa.String(length=100), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(fsp=3),
            server_default=sa.text("CURRENT_TIMESTAMP(3)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("idx_shop_session", "chat_messages", ["shop_name", "session_id"])
    op.create_index("idx_shop_created", "chat_messages", ["shop_name", "created_at"])


def downgrade() -> None:
    op.drop_index("idx_shop_session", table_name="chat_messages")
    op.drop_index("idx_shop_created", table_name="chat_messages")
    op.drop_table("chat_messages")
