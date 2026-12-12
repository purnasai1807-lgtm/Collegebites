"""Add durable local campus-edge transaction journal

Revision ID: 7a8b9c0d1e2f
Revises: 6e7f8a9b0c1d
"""

from alembic import op
import sqlalchemy as sa


revision = "7a8b9c0d1e2f"
down_revision = "6e7f8a9b0c1d"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if not insp.has_table("local_transaction_journal"):
        op.create_table(
            "local_transaction_journal",
            sa.Column("id", sa.UUID(), nullable=False),
            sa.Column("authority_id", sa.String(length=120), nullable=False),
            sa.Column("local_reference", sa.String(length=160), nullable=False),
            sa.Column("cloud_reference", sa.String(length=160), nullable=True),
            sa.Column("record_type", sa.String(length=48), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
            sa.Column("payload_json", sa.JSON(), nullable=False),
            sa.Column("payload_sha256", sa.String(length=64), nullable=False),
            sa.Column("order_id", sa.UUID(), nullable=True),
            sa.Column("payment_id", sa.UUID(), nullable=True),
            sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("conflict_reason", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["order_id"], ["orders.id"], ondelete="SET NULL"),
            sa.ForeignKeyConstraint(["payment_id"], ["payments.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint(
                "authority_id",
                "local_reference",
                name="uq_local_journal_authority_reference",
            ),
        )
        op.create_index(
            "ix_local_journal_authority_status",
            "local_transaction_journal",
            ["authority_id", "status"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("local_transaction_journal"):
        op.drop_index("ix_local_journal_authority_status", table_name="local_transaction_journal")
        op.drop_table("local_transaction_journal")
