"""Add provider_refund_id to wallet_topups for live Razorpay refund tracking and sync.

Revision ID: h8e9f0a1b2c3
Revises: g7d8e9f0a1b2
"""

from alembic import op
import sqlalchemy as sa


revision = "h8e9f0a1b2c3"
down_revision = "g7d8e9f0a1b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("wallet_topups"):
        cols = {c["name"] for c in insp.get_columns("wallet_topups")}
        if "provider_refund_id" not in cols:
            op.add_column("wallet_topups", sa.Column("provider_refund_id", sa.String(120), nullable=True))
            op.create_index("ix_wallet_topups_provider_refund_id", "wallet_topups", ["provider_refund_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("wallet_topups"):
        cols = {c["name"] for c in insp.get_columns("wallet_topups")}
        if "provider_refund_id" in cols:
            op.drop_index("ix_wallet_topups_provider_refund_id", table_name="wallet_topups")
            op.drop_column("wallet_topups", "provider_refund_id")
