"""Add unified wallet/razorpay refund columns, partial refund support, and split wallet payment fields.

Revision ID: g7d8e9f0a1b2
Revises: f6c7d8e9a0b1
"""

from alembic import op
import sqlalchemy as sa


revision = "g7d8e9f0a1b2"
down_revision = "f6c7d8e9a0b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    # 1. orders: split payment tracking
    if insp.has_table("orders"):
        o_cols = {c["name"] for c in insp.get_columns("orders")}
        if "wallet_amount_applied" not in o_cols:
            op.add_column(
                "orders",
                sa.Column("wallet_amount_applied", sa.Numeric(12, 2), nullable=False, server_default="0.00"),
            )
        if "wallet_debit_reference" not in o_cols:
            op.add_column(
                "orders",
                sa.Column("wallet_debit_reference", sa.String(140), nullable=True),
            )

    # 2. wallet_transactions: balance_before & status
    if insp.has_table("wallet_transactions"):
        wt_cols = {c["name"] for c in insp.get_columns("wallet_transactions")}
        if "balance_before" not in wt_cols:
            op.add_column(
                "wallet_transactions",
                sa.Column("balance_before", sa.Numeric(12, 2), nullable=True),
            )
        if "status" not in wt_cols:
            op.add_column(
                "wallet_transactions",
                sa.Column("status", sa.String(24), nullable=False, server_default="COMPLETED"),
            )

    # 3. refund_transactions: unified method, user_id, wallet_transaction_id, is_partial, drop restrictive unique for partial refunds
    if insp.has_table("refund_transactions"):
        rt_cols = {c["name"] for c in insp.get_columns("refund_transactions")}
        if "user_id" not in rt_cols:
            op.add_column(
                "refund_transactions",
                sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            )
            op.create_index("ix_refund_transactions_user_id", "refund_transactions", ["user_id"])
        if "refund_method" not in rt_cols:
            op.add_column(
                "refund_transactions",
                sa.Column("refund_method", sa.String(32), nullable=False, server_default="razorpay"),
            )
        if "wallet_transaction_id" not in rt_cols:
            op.add_column(
                "refund_transactions",
                sa.Column(
                    "wallet_transaction_id",
                    sa.Uuid(as_uuid=True),
                    sa.ForeignKey("wallet_transactions.id", ondelete="SET NULL"),
                    nullable=True,
                ),
            )
            if dialect == "postgresql":
                op.create_unique_constraint(
                    "uq_refund_tx_wallet_transaction_id",
                    "refund_transactions",
                    ["wallet_transaction_id"],
                )
            else:
                op.create_index(
                    "uq_refund_tx_wallet_transaction_id",
                    "refund_transactions",
                    ["wallet_transaction_id"],
                    unique=True,
                )
        if "is_partial" not in rt_cols:
            op.add_column(
                "refund_transactions",
                sa.Column(
                    "is_partial",
                    sa.Boolean(),
                    nullable=False,
                    server_default=sa.text("false") if dialect == "postgresql" else sa.text("0"),
                ),
            )

        # Allow multiple partial refunds against the same provider payment while protecting via idempotency_key + cumulative checks
        if dialect == "postgresql":
            op.execute(sa.text("ALTER TABLE refund_transactions DROP CONSTRAINT IF EXISTS uq_refund_order_provider_payment"))
            op.execute(
                sa.text(
                    "CREATE INDEX IF NOT EXISTS ix_refund_tx_order_payment "
                    "ON refund_transactions (order_id, original_provider_payment_id)"
                )
            )
        else:
            existing_idx = {i["name"] for i in insp.get_indexes("refund_transactions")}
            if "ix_refund_tx_order_payment" not in existing_idx:
                op.create_index(
                    "ix_refund_tx_order_payment",
                    "refund_transactions",
                    ["order_id", "original_provider_payment_id"],
                )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if insp.has_table("orders"):
        o_cols = {c["name"] for c in insp.get_columns("orders")}
        if "wallet_debit_reference" in o_cols:
            op.drop_column("orders", "wallet_debit_reference")
        if "wallet_amount_applied" in o_cols:
            op.drop_column("orders", "wallet_amount_applied")
    if insp.has_table("wallet_transactions"):
        wt_cols = {c["name"] for c in insp.get_columns("wallet_transactions")}
        if "status" in wt_cols:
            op.drop_column("wallet_transactions", "status")
        if "balance_before" in wt_cols:
            op.drop_column("wallet_transactions", "balance_before")
    if insp.has_table("refund_transactions"):
        rt_cols = {c["name"] for c in insp.get_columns("refund_transactions")}
        for col in ("is_partial", "wallet_transaction_id", "refund_method", "user_id"):
            if col in rt_cols:
                op.drop_column("refund_transactions", col)
