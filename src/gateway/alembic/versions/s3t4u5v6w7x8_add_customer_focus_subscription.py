"""add customer_id/subscribed to conversation_ref and focus to merchant binding

Revision ID: s3t4u5v6w7x8
Revises: r2s3t4u5v6w7
Create Date: 2026-08-13

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "s3t4u5v6w7x8"
down_revision: Union[str, Sequence[str], None] = "r2s3t4u5v6w7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "conversation_ref",
        sa.Column("customer_id", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "conversation_ref",
        sa.Column(
            "subscribed",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_index(
        "idx_cref_shop_customer",
        "conversation_ref",
        ["shop_name", "customer_id"],
    )
    op.add_column(
        "merchant_channel_binding",
        sa.Column("focused_bridge_id", sa.BigInteger(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("merchant_channel_binding", "focused_bridge_id")
    op.drop_index("idx_cref_shop_customer", table_name="conversation_ref")
    op.drop_column("conversation_ref", "subscribed")
    op.drop_column("conversation_ref", "customer_id")
