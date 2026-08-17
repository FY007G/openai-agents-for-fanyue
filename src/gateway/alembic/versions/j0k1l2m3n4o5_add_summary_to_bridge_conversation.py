"""add_summary_to_bridge_conversation

Revision ID: j0k1l2m3n4o5
Revises: i9j0k1l2m3n4
Create Date: 2026-08-10

Stores the human-handoff conversation summary on the takeover so a lazy-bind
merchant can be told who they took over and why (pushed as intro on binding).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'j0k1l2m3n4o5'
down_revision: Union[str, Sequence[str], None] = 'i9j0k1l2m3n4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        'bridge_conversation',
        sa.Column('summary', sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('bridge_conversation', 'summary')
