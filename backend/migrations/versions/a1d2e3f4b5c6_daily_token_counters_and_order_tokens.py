"""Add daily_token_counters and order-level paid pickup token columns/constraints

Revision ID: a1d2e3f4b5c6
Revises: 9c0d1e2f3a4b
"""

from alembic import op
import sqlalchemy as sa


revision = "a1d2e3f4b5c6"
down_revision = "9c0d1e2f3a4b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    if not insp.has_table("daily_token_counters"):
        op.create_table(
            "daily_token_counters",
            sa.Column("business_date", sa.Date(), nullable=False),
            sa.Column("last_token_number", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("business_date"),
        )

    if insp.has_table("orders"):
        order_cols = {c["name"] for c in insp.get_columns("orders")}
        if "token_business_date" not in order_cols:
            op.add_column("orders", sa.Column("token_business_date", sa.Date(), nullable=True))
        if "daily_token_number" not in order_cols:
            op.add_column("orders", sa.Column("daily_token_number", sa.Integer(), nullable=True))
        if "token_id" not in order_cols:
            op.add_column("orders", sa.Column("token_id", sa.String(length=32), nullable=True))
        if "paid_at" not in order_cols:
            op.add_column("orders", sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True))

        order_idx = {i["name"] for i in insp.get_indexes("orders")}
        order_uqs = {u["name"] for u in insp.get_unique_constraints("orders") if u.get("name")}
        if "ix_orders_token_business_date" not in order_idx:
            op.create_index("ix_orders_token_business_date", "orders", ["token_business_date"])
        if "ix_orders_token_id" not in order_idx and "uq_orders_token_id" not in order_uqs:
            op.create_index("ix_orders_token_id", "orders", ["token_id"], unique=True)
        if "uq_orders_token_date_number" not in order_uqs and "uq_orders_token_date_number" not in order_idx:
            if dialect == "postgresql":
                op.create_unique_constraint(
                    "uq_orders_token_date_number", "orders", ["token_business_date", "daily_token_number"]
                )
            else:
                op.create_index(
                    "uq_orders_token_date_number",
                    "orders",
                    ["token_business_date", "daily_token_number"],
                    unique=True,
                )
        if dialect == "postgresql":
            order_checks = {c["name"] for c in insp.get_check_constraints("orders") if c.get("name")}
            if "ck_orders_daily_token_positive" not in order_checks:
                op.create_check_constraint(
                    "ck_orders_daily_token_positive",
                    "orders",
                    "daily_token_number IS NULL OR daily_token_number > 0",
                )

    if dialect == "postgresql":
        if insp.has_table("pickup_tokens"):
            op.execute("ALTER TABLE pickup_tokens ALTER COLUMN token_code TYPE VARCHAR(32)")
            pt_checks = {c["name"] for c in insp.get_check_constraints("pickup_tokens") if c.get("name")}
            if "ck_pickup_tokens_seq_positive" not in pt_checks:
                op.create_check_constraint(
                    "ck_pickup_tokens_seq_positive",
                    "pickup_tokens",
                    "sequence_number > 0",
                )
        if insp.has_table("receipts"):
            op.execute("ALTER TABLE receipts ALTER COLUMN pickup_token_code TYPE VARCHAR(32)")


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name

    if dialect == "postgresql":
        if insp.has_table("pickup_tokens"):
            pt_checks = {c["name"] for c in insp.get_check_constraints("pickup_tokens") if c.get("name")}
            if "ck_pickup_tokens_seq_positive" in pt_checks:
                op.drop_constraint("ck_pickup_tokens_seq_positive", "pickup_tokens", type_="check")
        if insp.has_table("orders"):
            order_checks = {c["name"] for c in insp.get_check_constraints("orders") if c.get("name")}
            if "ck_orders_daily_token_positive" in order_checks:
                op.drop_constraint("ck_orders_daily_token_positive", "orders", type_="check")

    if insp.has_table("orders"):
        order_idx = {i["name"] for i in insp.get_indexes("orders")}
        order_uqs = {u["name"] for u in insp.get_unique_constraints("orders") if u.get("name")}
        if dialect == "postgresql" and "uq_orders_token_date_number" in order_uqs:
            op.drop_constraint("uq_orders_token_date_number", "orders", type_="unique")
        elif "uq_orders_token_date_number" in order_idx:
            op.drop_index("uq_orders_token_date_number", table_name="orders")
        if "ix_orders_token_id" in order_idx:
            op.drop_index("ix_orders_token_id", table_name="orders")
        if "ix_orders_token_business_date" in order_idx:
            op.drop_index("ix_orders_token_business_date", table_name="orders")
        order_cols = {c["name"] for c in insp.get_columns("orders")}
        for col in ("paid_at", "token_id", "daily_token_number", "token_business_date"):
            if col in order_cols:
                op.drop_column("orders", col)

    if insp.has_table("daily_token_counters"):
        op.drop_table("daily_token_counters")
