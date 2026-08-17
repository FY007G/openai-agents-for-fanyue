"""add_tracking_tables

Revision ID: ced360638b10
Revises: c7f2a1d8e3b4
Create Date: 2026-06-19 02:25:23.014785

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'ced360638b10'
down_revision: Union[str, Sequence[str], None] = 'c7f2a1d8e3b4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('visitor_sessions',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('shop', sa.String(length=255), nullable=False),
        sa.Column('visitor_id', sa.String(length=255), nullable=False),
        sa.Column('user_agent', sa.String(length=512), nullable=True),
        sa.Column('referrer', sa.String(length=2048), nullable=True),
        sa.Column('landing_page', sa.String(length=2048), nullable=True),
        sa.Column('ip', sa.String(length=45), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.Column('last_active_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_vs_shop_visitor', 'visitor_sessions', ['shop', 'visitor_id'], unique=False)

    op.create_table('behavior_events',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('shop', sa.String(length=255), nullable=False),
        sa.Column('session_id', sa.String(length=36), nullable=False),
        sa.Column('event_type', sa.String(length=50), nullable=False),
        sa.Column('product_id', sa.String(length=255), nullable=True),
        sa.Column('product_title', sa.String(length=500), nullable=True),
        sa.Column('variant_id', sa.String(length=255), nullable=True),
        sa.Column('query', sa.String(length=1000), nullable=True),
        sa.Column('cart_token', sa.String(length=255), nullable=True),
        sa.Column('order_id', sa.String(length=255), nullable=True),
        sa.Column('value', sa.Float(), nullable=True),
        sa.Column('currency', sa.String(length=10), nullable=True),
        sa.Column('page_url', sa.String(length=2048), nullable=True),
        sa.Column('page_title', sa.String(length=500), nullable=True),
        sa.Column('metadata', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index('idx_be_session', 'behavior_events', ['session_id'], unique=False)
    op.create_index('idx_be_shop_created', 'behavior_events', ['shop', 'created_at'], unique=False)
    op.create_index('idx_be_shop_event', 'behavior_events', ['shop', 'event_type'], unique=False)

    op.create_table('metrics_hourly',
        sa.Column('id', sa.String(length=36), nullable=False),
        sa.Column('shop', sa.String(length=255), nullable=False),
        sa.Column('hour_bucket', sa.DateTime(), nullable=False),
        sa.Column('event_type', sa.String(length=50), nullable=False),
        sa.Column('currency', sa.String(length=10), server_default='', nullable=False),
        sa.Column('count', sa.Integer(), server_default='0', nullable=False),
        sa.Column('sum_value', sa.Float(), server_default='0', nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('shop', 'hour_bucket', 'event_type', 'currency', name='uq_metrics_shop_hour_type_currency'),
    )
    op.create_index('idx_mh_shop_hour', 'metrics_hourly', ['shop', 'hour_bucket'], unique=False)


def downgrade() -> None:
    op.drop_index('idx_mh_shop_hour', table_name='metrics_hourly')
    op.drop_table('metrics_hourly')
    op.drop_index('idx_be_shop_event', table_name='behavior_events')
    op.drop_index('idx_be_shop_created', table_name='behavior_events')
    op.drop_index('idx_be_session', table_name='behavior_events')
    op.drop_table('behavior_events')
    op.drop_index('idx_vs_shop_visitor', table_name='visitor_sessions')
    op.drop_table('visitor_sessions')
