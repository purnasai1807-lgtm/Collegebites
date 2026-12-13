"""Add durable daily auto-reset sequence counters for orders and receipts

Revision ID: 9c0d1e2f3a4b
Revises: 8b9c0d1e2f3a
"""

from alembic import op
import sqlalchemy as sa


revision = "9c0d1e2f3a4b"
down_revision = "8b9c0d1e2f3a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    if not insp.has_table("daily_sequence_counters"):
        op.create_table(
            "daily_sequence_counters",
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.Column("sequence_type", sa.String(length=32), nullable=False),
            sa.Column("business_date", sa.Date(), nullable=False),
            sa.Column("last_sequence", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("sequence_type", "business_date", name="uq_daily_seq_type_date"),
        )
        op.create_index("ix_daily_sequence_counters_business_date", "daily_sequence_counters", ["business_date"])

    if insp.has_table("orders"):
        order_cols = {c["name"] for c in insp.get_columns("orders")}
        if "business_date" not in order_cols:
            op.add_column("orders", sa.Column("business_date", sa.Date(), nullable=True))
        if "daily_order_sequence" not in order_cols:
            op.add_column("orders", sa.Column("daily_order_sequence", sa.Integer(), nullable=True))

        order_idx = {i["name"] for i in insp.get_indexes("orders")}
        if "ix_orders_business_date" not in order_idx:
            op.create_index("ix_orders_business_date", "orders", ["business_date"])
        order_uqs = {u["name"] for u in insp.get_unique_constraints("orders") if u.get("name")}
        if "uq_orders_business_date_seq" not in order_uqs and "uq_orders_business_date_seq" not in order_idx:
            if dialect == "postgresql":
                op.create_unique_constraint(
                    "uq_orders_business_date_seq", "orders", ["business_date", "daily_order_sequence"]
                )
            else:
                op.create_index(
                    "uq_orders_business_date_seq", "orders", ["business_date", "daily_order_sequence"], unique=True
                )

    if insp.has_table("receipts"):
        rec_cols = {c["name"] for c in insp.get_columns("receipts")}
        if "business_date" not in rec_cols:
            op.add_column("receipts", sa.Column("business_date", sa.Date(), nullable=True))
        if "daily_receipt_sequence" not in rec_cols:
            op.add_column("receipts", sa.Column("daily_receipt_sequence", sa.Integer(), nullable=True))

        rec_idx = {i["name"] for i in insp.get_indexes("receipts")}
        if "ix_receipts_business_date" not in rec_idx:
            op.create_index("ix_receipts_business_date", "receipts", ["business_date"])
        rec_uqs = {u["name"] for u in insp.get_unique_constraints("receipts") if u.get("name")}
        if "uq_receipts_business_date_seq" not in rec_uqs and "uq_receipts_business_date_seq" not in rec_idx:
            if dialect == "postgresql":
                op.create_unique_constraint(
                    "uq_receipts_business_date_seq", "receipts", ["business_date", "daily_receipt_sequence"]
                )
            else:
                op.create_index(
                    "uq_receipts_business_date_seq", "receipts", ["business_date", "daily_receipt_sequence"], unique=True
                )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    if insp.has_table("receipts"):
        rec_idx = {i["name"] for i in insp.get_indexes("receipts")}
        rec_uqs = {u["name"] for u in insp.get_unique_constraints("receipts") if u.get("name")}
        if dialect == "postgresql" and "uq_receipts_business_date_seq" in rec_uqs:
            op.drop_constraint("uq_receipts_business_date_seq", "receipts", type_="unique")
        elif "uq_receipts_business_date_seq" in rec_idx:
            op.drop_index("uq_receipts_business_date_seq", table_name="receipts")
        if "ix_receipts_business_date" in rec_idx:
            op.drop_index("ix_receipts_business_date", table_name="receipts")
        rec_cols = {c["name"] for c in insp.get_columns("receipts")}
        if "daily_receipt_sequence" in rec_cols:
            op.drop_column("receipts", "daily_receipt_sequence")
        if "business_date" in rec_cols:
            op.drop_column("receipts", "business_date")

    if insp.has_table("orders"):
        order_idx = {i["name"] for i in insp.get_indexes("orders")}
        order_uqs = {u["name"] for u in insp.get_unique_constraints("orders") if u.get("name")}
        if dialect == "postgresql" and "uq_orders_business_date_seq" in order_uqs:
            op.drop_constraint("uq_orders_business_date_seq", "orders", type_="unique")
        elif "uq_orders_business_date_seq" in order_idx:
            op.drop_index("uq_orders_business_date_seq", table_name="orders")
        if "ix_orders_business_date" in order_idx:
            op.drop_index("ix_orders_business_date", table_name="orders")
        order_cols = {c["name"] for c in insp.get_columns("orders")}
        if "daily_order_sequence" in order_cols:
            op.drop_column("orders", "daily_order_sequence")
        if "business_date" in order_cols:
            op.drop_column("orders", "business_date")

    if insp.has_table("daily_sequence_counters"):
        op.drop_index("ix_daily_sequence_counters_business_date", table_name="daily_sequence_counters")
        op.drop_table("daily_sequence_counters")
