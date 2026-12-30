"""Add menu item portion stock, spend-only wallet ledger, top-ups, and exception refunds

Revision ID: a7b8c9d0e1f2
Revises: d4a5b6c7e8f9
"""

from alembic import op
import sqlalchemy as sa


revision = "a7b8c9d0e1f2"
down_revision = "d4a5b6c7e8f9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name
    bool_false = sa.text("false") if dialect == "postgresql" else "0"

    if insp.has_table("food_items"):
        cols = {c["name"] for c in insp.get_columns("food_items")}
        if "available_portions" not in cols:
            op.add_column("food_items", sa.Column("available_portions", sa.Integer(), nullable=True))
        if dialect == "postgresql":
            op.execute(
                """
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM pg_constraint WHERE conname = 'ck_food_items_available_portions_non_negative'
                    ) THEN
                        ALTER TABLE food_items
                        ADD CONSTRAINT ck_food_items_available_portions_non_negative
                        CHECK (available_portions IS NULL OR available_portions >= 0);
                    END IF;
                END $$;
                """
            )

    if insp.has_table("orders"):
        cols = {c["name"] for c in insp.get_columns("orders")}
        if "failure_reason" not in cols:
            op.add_column("orders", sa.Column("failure_reason", sa.String(length=255), nullable=True))
        if "portion_deducted" not in cols:
            op.add_column(
                "orders",
                sa.Column("portion_deducted", sa.Boolean(), nullable=False, server_default=bool_false),
            )

    if not insp.has_table("wallets"):
        op.create_table(
            "wallets",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("balance", sa.Numeric(12, 2), nullable=False, server_default="0.00"),
            sa.Column("currency", sa.String(length=8), nullable=False, server_default="INR"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("user_id", name="uq_wallets_user_id"),
            sa.CheckConstraint("balance >= 0", name="ck_wallets_balance_non_negative"),
        )
        op.create_index("ix_wallets_user_id", "wallets", ["user_id"])

    if not insp.has_table("wallet_transactions"):
        op.create_table(
            "wallet_transactions",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("wallet_id", sa.Uuid(as_uuid=True), sa.ForeignKey("wallets.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("entry_type", sa.String(length=24), nullable=False),
            sa.Column("direction", sa.String(length=12), nullable=False),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("balance_after", sa.Numeric(12, 2), nullable=False),
            sa.Column("reference", sa.String(length=140), nullable=False),
            sa.Column("order_id", sa.Uuid(as_uuid=True), sa.ForeignKey("orders.id", ondelete="SET NULL"), nullable=True),
            sa.Column("payment_id", sa.Uuid(as_uuid=True), sa.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("description", sa.String(length=255), nullable=True),
            sa.Column("metadata_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("reference", name="uq_wallet_transactions_reference"),
            sa.CheckConstraint("amount > 0", name="ck_wallet_tx_amount_positive"),
            sa.CheckConstraint("balance_after >= 0", name="ck_wallet_tx_balance_after_non_negative"),
            sa.CheckConstraint("entry_type IN ('topup', 'purchase', 'refund')", name="ck_wallet_tx_entry_type"),
            sa.CheckConstraint("direction IN ('credit', 'debit')", name="ck_wallet_tx_direction"),
        )
        op.create_index("ix_wallet_transactions_wallet_id", "wallet_transactions", ["wallet_id"])
        op.create_index("ix_wallet_transactions_user_id", "wallet_transactions", ["user_id"])
        op.create_index("ix_wallet_transactions_order_id", "wallet_transactions", ["order_id"])
        op.create_index("ix_wallet_transactions_payment_id", "wallet_transactions", ["payment_id"])
        op.create_index("ix_wallet_tx_wallet_created", "wallet_transactions", ["wallet_id", "created_at"])
        op.create_index("ix_wallet_tx_user_created", "wallet_transactions", ["user_id", "created_at"])

    if not insp.has_table("wallet_topups"):
        op.create_table(
            "wallet_topups",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("wallet_id", sa.Uuid(as_uuid=True), sa.ForeignKey("wallets.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("currency", sa.String(length=8), nullable=False, server_default="INR"),
            sa.Column("provider", sa.String(length=32), nullable=False, server_default="razorpay"),
            sa.Column("razorpay_order_id", sa.String(length=120), nullable=False),
            sa.Column("razorpay_payment_id", sa.String(length=120), nullable=True),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="PENDING"),
            sa.Column("failure_reason", sa.String(length=255), nullable=True),
            sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("razorpay_order_id", name="uq_wallet_topups_rzp_order_id"),
            sa.UniqueConstraint("razorpay_payment_id", name="uq_wallet_topups_rzp_payment_id"),
            sa.CheckConstraint("amount > 0", name="ck_wallet_topups_amount_positive"),
        )
        op.create_index("ix_wallet_topups_wallet_id", "wallet_topups", ["wallet_id"])
        op.create_index("ix_wallet_topups_user_id", "wallet_topups", ["user_id"])
        op.create_index("ix_wallet_topups_razorpay_order_id", "wallet_topups", ["razorpay_order_id"])
        op.create_index("ix_wallet_topups_razorpay_payment_id", "wallet_topups", ["razorpay_payment_id"])
        op.create_index("ix_wallet_topups_user_created", "wallet_topups", ["user_id", "created_at"])

    if not insp.has_table("pending_refunds"):
        op.create_table(
            "pending_refunds",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("order_id", sa.Uuid(as_uuid=True), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("payment_id", sa.Uuid(as_uuid=True), sa.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True),
            sa.Column(
                "custom_qr_payment_id",
                sa.Uuid(as_uuid=True),
                sa.ForeignKey("custom_qr_payments.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("currency", sa.String(length=8), nullable=False, server_default="INR"),
            sa.Column("refund_reason_code", sa.String(length=40), nullable=False),
            sa.Column("refund_method", sa.String(length=32), nullable=False),
            sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
            sa.Column("idempotency_key", sa.String(length=160), nullable=False),
            sa.Column("provider_refund_id", sa.String(length=120), nullable=True),
            sa.Column("reason", sa.String(length=255), nullable=True),
            sa.Column("error_detail", sa.Text(), nullable=True),
            sa.Column("resolution_notes", sa.Text(), nullable=True),
            sa.Column("resolved_by_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("idempotency_key", name="uq_pending_refunds_idempotency_key"),
            sa.CheckConstraint("amount > 0", name="ck_pending_refunds_amount_positive"),
        )
        op.create_index("ix_pending_refunds_status_created", "pending_refunds", ["status", "created_at"])
        op.create_index("ix_pending_refunds_order_id", "pending_refunds", ["order_id"])
        op.create_index("ix_pending_refunds_user_id", "pending_refunds", ["user_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    for tbl in ("pending_refunds", "wallet_topups", "wallet_transactions", "wallets"):
        if insp.has_table(tbl):
            op.drop_table(tbl)

    if insp.has_table("orders"):
        cols = {c["name"] for c in insp.get_columns("orders")}
        if "portion_deducted" in cols:
            op.drop_column("orders", "portion_deducted")
        if "failure_reason" in cols:
            op.drop_column("orders", "failure_reason")

    if insp.has_table("food_items"):
        if dialect == "postgresql":
            op.execute(
                "ALTER TABLE food_items DROP CONSTRAINT IF EXISTS ck_food_items_available_portions_non_negative"
            )
        cols = {c["name"] for c in insp.get_columns("food_items")}
        if "available_portions" in cols:
            op.drop_column("food_items", "available_portions")
