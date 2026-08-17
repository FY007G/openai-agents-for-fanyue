"""add_source_to_tracking

Revision ID: f6e5d4c3b2a1
Revises: a1b2c3d4e5f6
Create Date: 2026-06-20

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'f6e5d4c3b2a1'
down_revision: Union[str, Sequence[str], None] = 'a1b2c3d4e5f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add source column to behavior_events
    op.add_column('behavior_events', sa.Column('source', sa.String(length=20), nullable=False, server_default='pixel'))

    # Add source column to metrics_hourly
    op.add_column('metrics_hourly', sa.Column('source', sa.String(length=20), nullable=False, server_default='pixel'))

    # Replace unique constraint to include source
    op.drop_constraint('uq_metrics_shop_hour_type_currency', 'metrics_hourly', type_='unique')
    op.create_unique_constraint(
        'uq_metrics_shop_hour_type_currency_source',
        'metrics_hourly',
        ['shop', 'hour_bucket', 'event_type', 'currency', 'source'],
    )


def downgrade() -> None:
    # Revert unique constraint
    op.drop_constraint('uq_metrics_shop_hour_type_currency_source', 'metrics_hourly', type_='unique')
    op.create_unique_constraint(
        'uq_metrics_shop_hour_type_currency',
        'metrics_hourly',
        ['shop', 'hour_bucket', 'event_type', 'currency'],
    )

    # Drop source columns
    op.drop_column('metrics_hourly', 'source')
    op.drop_column('behavior_events', 'source')
