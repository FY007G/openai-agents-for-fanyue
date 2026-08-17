"""add refresh_token to shops

Revision ID: d7a8b9c0e1f2
Revises: f6e5d4c3b2a1
Create Date: 2026-06-20 12:15:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d7a8b9c0e1f2"
down_revision: Union[str, Sequence[str], None] = "f6e5d4c3b2a1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("shops", sa.Column("refresh_token", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("shops", "refresh_token")
