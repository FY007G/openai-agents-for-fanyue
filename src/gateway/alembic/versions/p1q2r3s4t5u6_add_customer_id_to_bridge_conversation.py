"""add_customer_id_to_bridge_conversation

Revision ID: p1q2r3s4t5u6
Revises: j0k1l2m3n4o5
Create Date: 2026-08-10

Stores the customer identity on the takeover so a lazy-bind merchant is told
WHO requested the handoff (e.g. "顾客邮箱 xxx") alongside the summary.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'p1q2r3s4t5u6'
down_revision: Union[str, Sequence[str], None] = 'j0k1l2m3n4o5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'bridge_conversation',
        sa.Column('customer_id', sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('bridge_conversation', 'customer_id')
