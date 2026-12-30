"""Add real-time stock reservations, item stock counters, refund transactions, and payment/inventory audit logs.

Revision ID: e5b6c7d8f9a0
Revises: a7b8c9d0e1f2
"""

from alembic import op
import sqlalchemy as sa


revision = "e5b6c7d8f9a0"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name
    is_pg = dialect == "postgresql"

    if insp.has_table("food_items"):
        cols = {c["name"] for c in insp.get_columns("food_items")}
        if "available_portions" not in cols:
            op.add_column("food_items", sa.Column("available_portions", sa.Integer(), nullable=True))
        if "reserved_quantity" not in cols:
            op.add_column(
                "food_items",
                sa.Column("reserved_quantity", sa.Integer(), nullable=False, server_default="0"),
            )
        if is_pg:
            existing_checks = {ck["name"] for ck in insp.get_check_constraints("food_items")}
            # Clean up any temporary pre-rebase stock_quantity constraints/column cleanly
            for old_ck in ("ck_food_items_reserved_le_stock", "ck_food_items_stock_nonneg"):
                if old_ck in existing_checks:
                    op.drop_constraint(old_ck, "food_items", type_="check")
            if "stock_quantity" in cols:
                op.drop_column("food_items", "stock_quantity")
            existing_checks = {ck["name"] for ck in insp.get_check_constraints("food_items")}
            if "ck_food_items_reserved_nonneg" not in existing_checks:
                op.create_check_constraint(
                    "ck_food_items_reserved_nonneg", "food_items", "reserved_quantity >= 0"
                )
            if "ck_food_items_reserved_le_portions" not in existing_checks:
                op.create_check_constraint(
                    "ck_food_items_reserved_le_portions",
                    "food_items",
                    "available_portions IS NULL OR reserved_quantity <= available_portions",
                )

    if not insp.has_table("stock_reservations"):
        op.create_table(
            "stock_reservations",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("reservation_code", sa.String(48), nullable=False),
            sa.Column("order_id", sa.Uuid(as_uuid=True), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("guest_session_id", sa.String(120), nullable=True),
            sa.Column("canteen_id", sa.Uuid(as_uuid=True), sa.ForeignKey("canteens.id", ondelete="CASCADE"), nullable=False),
            sa.Column("status", sa.String(32), nullable=False, server_default="RESERVED"),
            sa.Column("payment_reference", sa.String(120), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("failure_reason", sa.Text(), nullable=True),
            sa.Column("metadata_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("reservation_code", name="uq_stock_reservations_code"),
            sa.UniqueConstraint("order_id", name="uq_stock_reservations_order_id"),
        )
        op.create_index("ix_stock_reservations_code", "stock_reservations", ["reservation_code"])
        op.create_index("ix_stock_reservations_order_id", "stock_reservations", ["order_id"])
        op.create_index("ix_stock_reservations_user_id", "stock_reservations", ["user_id"])
        op.create_index("ix_stock_reservations_canteen_id", "stock_reservations", ["canteen_id"])
        op.create_index("ix_stock_reservations_status", "stock_reservations", ["status"])
        op.create_index("ix_stock_reservations_payment_ref", "stock_reservations", ["payment_reference"])
        op.create_index("ix_stock_reservations_expires_at", "stock_reservations", ["expires_at"])
        op.create_index("ix_stock_res_status_expires", "stock_reservations", ["status", "expires_at"])
        op.create_index("ix_stock_res_canteen_status", "stock_reservations", ["canteen_id", "status"])

    if not insp.has_table("reservation_items"):
        op.create_table(
            "reservation_items",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("reservation_id", sa.Uuid(as_uuid=True), sa.ForeignKey("stock_reservations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("order_id", sa.Uuid(as_uuid=True), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("food_item_id", sa.Uuid(as_uuid=True), sa.ForeignKey("food_items.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("item_name", sa.String(160), nullable=False),
            sa.Column("quantity", sa.Integer(), nullable=False),
            sa.Column("unit_price", sa.Numeric(12, 2), nullable=False, server_default="0.00"),
            sa.Column("status", sa.String(32), nullable=False, server_default="RESERVED"),
            sa.Column("deducted_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("reservation_id", "food_item_id", name="uq_reservation_item_per_food"),
            sa.CheckConstraint("quantity > 0", name="ck_reservation_items_qty_pos"),
        )
        op.create_index("ix_reservation_items_res_id", "reservation_items", ["reservation_id"])
        op.create_index("ix_reservation_items_order_id", "reservation_items", ["order_id"])
        op.create_index("ix_reservation_items_food_item_id", "reservation_items", ["food_item_id"])
        op.create_index("ix_reservation_items_status", "reservation_items", ["status"])

    if not insp.has_table("refund_transactions"):
        op.create_table(
            "refund_transactions",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("refund_reference", sa.String(64), nullable=False),
            sa.Column("idempotency_key", sa.String(160), nullable=False),
            sa.Column("order_id", sa.Uuid(as_uuid=True), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("payment_id", sa.Uuid(as_uuid=True), sa.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reservation_id", sa.Uuid(as_uuid=True), sa.ForeignKey("stock_reservations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("canteen_id", sa.Uuid(as_uuid=True), sa.ForeignKey("canteens.id", ondelete="CASCADE"), nullable=False),
            sa.Column("provider", sa.String(32), nullable=False, server_default="razorpay"),
            sa.Column("original_provider_payment_id", sa.String(120), nullable=True),
            sa.Column("provider_refund_id", sa.String(120), nullable=True),
            sa.Column("amount", sa.Numeric(12, 2), nullable=False),
            sa.Column("currency", sa.String(10), nullable=False, server_default="INR"),
            sa.Column("reason", sa.String(255), nullable=False),
            sa.Column("status", sa.String(32), nullable=False, server_default="REFUND_PENDING"),
            sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_retries", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("initiated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("failure_reason", sa.Text(), nullable=True),
            sa.Column("gateway_response_json", sa.JSON(), nullable=True),
            sa.Column("initiated_by_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.UniqueConstraint("refund_reference", name="uq_refund_transactions_ref"),
            sa.UniqueConstraint("idempotency_key", name="uq_refund_transactions_idem_key"),
            sa.UniqueConstraint("provider_refund_id", name="uq_refund_transactions_provider_ref"),
            sa.UniqueConstraint("order_id", "original_provider_payment_id", name="uq_refund_order_provider_payment"),
            sa.CheckConstraint("amount >= 0", name="ck_refund_transactions_amount_nonneg"),
        )
        op.create_index("ix_refund_transactions_order_id", "refund_transactions", ["order_id"])
        op.create_index("ix_refund_transactions_payment_id", "refund_transactions", ["payment_id"])
        op.create_index("ix_refund_transactions_res_id", "refund_transactions", ["reservation_id"])
        op.create_index("ix_refund_transactions_canteen_id", "refund_transactions", ["canteen_id"])
        op.create_index("ix_refund_transactions_orig_pay", "refund_transactions", ["original_provider_payment_id"])
        op.create_index("ix_refund_transactions_status", "refund_transactions", ["status"])
        op.create_index("ix_refund_transactions_next_retry", "refund_transactions", ["next_retry_at"])
        op.create_index("ix_refund_tx_status_retry", "refund_transactions", ["status", "next_retry_at"])
        op.create_index("ix_refund_tx_canteen_status", "refund_transactions", ["canteen_id", "status"])

    if not insp.has_table("order_payment_events"):
        op.create_table(
            "order_payment_events",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("order_id", sa.Uuid(as_uuid=True), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("payment_id", sa.Uuid(as_uuid=True), sa.ForeignKey("payments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reservation_id", sa.Uuid(as_uuid=True), sa.ForeignKey("stock_reservations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("refund_id", sa.Uuid(as_uuid=True), sa.ForeignKey("refund_transactions.id", ondelete="SET NULL"), nullable=True),
            sa.Column("canteen_id", sa.Uuid(as_uuid=True), sa.ForeignKey("canteens.id", ondelete="SET NULL"), nullable=True),
            sa.Column("event_type", sa.String(64), nullable=False),
            sa.Column("source", sa.String(48), nullable=False),
            sa.Column("status_before", sa.String(40), nullable=True),
            sa.Column("status_after", sa.String(40), nullable=True),
            sa.Column("external_reference", sa.String(120), nullable=True),
            sa.Column("details_json", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_order_payment_events_order_id", "order_payment_events", ["order_id"])
        op.create_index("ix_order_payment_events_canteen_id", "order_payment_events", ["canteen_id"])
        op.create_index("ix_order_payment_events_type", "order_payment_events", ["event_type"])
        op.create_index("ix_order_payment_events_ext_ref", "order_payment_events", ["external_reference"])
        op.create_index("ix_order_payment_events_created_at", "order_payment_events", ["created_at"])
        op.create_index("ix_order_payment_events_order_created", "order_payment_events", ["order_id", "created_at"])

    if not insp.has_table("inventory_transactions"):
        op.create_table(
            "inventory_transactions",
            sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
            sa.Column("canteen_id", sa.Uuid(as_uuid=True), sa.ForeignKey("canteens.id", ondelete="CASCADE"), nullable=False),
            sa.Column("food_item_id", sa.Uuid(as_uuid=True), sa.ForeignKey("food_items.id", ondelete="SET NULL"), nullable=True),
            sa.Column("inventory_item_id", sa.Uuid(as_uuid=True), sa.ForeignKey("inventory_items.id", ondelete="SET NULL"), nullable=True),
            sa.Column("order_id", sa.Uuid(as_uuid=True), sa.ForeignKey("orders.id", ondelete="SET NULL"), nullable=True),
            sa.Column("reservation_id", sa.Uuid(as_uuid=True), sa.ForeignKey("stock_reservations.id", ondelete="SET NULL"), nullable=True),
            sa.Column("transaction_type", sa.String(32), nullable=False),
            sa.Column("quantity_delta", sa.Integer(), nullable=False),
            sa.Column("stock_before", sa.Integer(), nullable=True),
            sa.Column("stock_after", sa.Integer(), nullable=True),
            sa.Column("reserved_before", sa.Integer(), nullable=True),
            sa.Column("reserved_after", sa.Integer(), nullable=True),
            sa.Column("actor_user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("notes", sa.String(255), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_inv_tx_canteen_id", "inventory_transactions", ["canteen_id"])
        op.create_index("ix_inv_tx_food_item_id", "inventory_transactions", ["food_item_id"])
        op.create_index("ix_inv_tx_inventory_item_id", "inventory_transactions", ["inventory_item_id"])
        op.create_index("ix_inv_tx_order_id", "inventory_transactions", ["order_id"])
        op.create_index("ix_inv_tx_res_id", "inventory_transactions", ["reservation_id"])
        op.create_index("ix_inv_tx_type", "inventory_transactions", ["transaction_type"])
        op.create_index("ix_inv_tx_created_at", "inventory_transactions", ["created_at"])
        op.create_index("ix_inv_tx_canteen_created", "inventory_transactions", ["canteen_id", "created_at"])
        op.create_index("ix_inv_tx_food_created", "inventory_transactions", ["food_item_id", "created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in (
        "inventory_transactions",
        "order_payment_events",
        "refund_transactions",
        "reservation_items",
        "stock_reservations",
    ):
        if insp.has_table(tbl):
            op.drop_table(tbl)
    if insp.has_table("food_items"):
        cols = {c["name"] for c in insp.get_columns("food_items")}
        if bind.dialect.name == "postgresql":
            existing_checks = {ck["name"] for ck in insp.get_check_constraints("food_items")}
            for ck in (
                "ck_food_items_reserved_le_portions",
                "ck_food_items_reserved_nonneg",
            ):
                if ck in existing_checks:
                    op.drop_constraint(ck, "food_items", type_="check")
        if "reserved_quantity" in cols:
            op.drop_column("food_items", "reserved_quantity")
