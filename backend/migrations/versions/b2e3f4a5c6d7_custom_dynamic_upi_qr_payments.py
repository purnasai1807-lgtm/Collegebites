"""Add independent Custom Dynamic UPI QR payment tables

Revision ID: b2e3f4a5c6d7
Revises: a1d2e3f4b5c6
"""

from alembic import op
import sqlalchemy as sa


revision = "b2e3f4a5c6d7"
down_revision = "a1d2e3f4b5c6"
branch_labels = None
depends_on = None


def _uuid_col(name: str, *, nullable: bool = False):
    return sa.Column(name, sa.UUID(), nullable=nullable)


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    dialect = bind.dialect.name
    money_type = sa.Numeric(12, 2)

    if not insp.has_table("custom_qr_payments"):
        op.create_table(
            "custom_qr_payments",
            _uuid_col("id"),
            sa.Column("order_id", sa.UUID(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("student_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("canteen_id", sa.UUID(), sa.ForeignKey("canteens.id", ondelete="RESTRICT"), nullable=False),
            sa.Column("provider_name", sa.String(64), nullable=False, server_default="unconfigured"),
            sa.Column("environment", sa.String(16), nullable=False, server_default="sandbox"),
            sa.Column("merchant_id", sa.String(120), nullable=True),
            sa.Column("merchant_reference", sa.String(120), nullable=False),
            sa.Column("idempotency_key", sa.String(140), nullable=True),
            sa.Column("provider_payment_reference", sa.String(160), nullable=True),
            sa.Column("provider_transaction_reference", sa.String(160), nullable=True),
            sa.Column("qr_reference", sa.String(160), nullable=True),
            sa.Column("qr_payload", sa.Text(), nullable=True),
            sa.Column("qr_image_url", sa.Text(), nullable=True),
            sa.Column("qr_format", sa.String(32), nullable=True),
            sa.Column("single_use", sa.Boolean(), nullable=False, server_default=sa.text("true") if dialect == "postgresql" else "1"),
            sa.Column("amount", money_type, nullable=False),
            sa.Column("currency", sa.String(8), nullable=False, server_default="INR"),
            sa.Column("status", sa.String(32), nullable=False, server_default="CREATED"),
            sa.Column("refund_status", sa.String(32), nullable=False, server_default="NONE"),
            sa.Column("refunded_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("failure_code", sa.String(64), nullable=True),
            sa.Column("failure_reason", sa.String(255), nullable=True),
            sa.Column("review_reason", sa.String(255), nullable=True),
            sa.Column("provider_metadata", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("order_id", name="uq_cqr_payments_order"),
            sa.UniqueConstraint("merchant_reference", name="uq_cqr_payments_merchant_ref"),
            sa.UniqueConstraint("idempotency_key", name="uq_cqr_payments_idem_key"),
            sa.UniqueConstraint("provider_payment_reference", name="uq_cqr_payments_prov_pay_ref"),
            sa.UniqueConstraint("provider_transaction_reference", name="uq_cqr_payments_prov_tx_ref"),
            sa.UniqueConstraint("qr_reference", name="uq_cqr_payments_qr_ref_uq"),
            sa.CheckConstraint("amount > 0", name="ck_cqr_payments_amount_positive"),
        )
        op.create_index("ix_cqr_payments_order_id", "custom_qr_payments", ["order_id"])
        op.create_index("ix_cqr_payments_student_id", "custom_qr_payments", ["student_id"])
        op.create_index("ix_cqr_payments_canteen_id", "custom_qr_payments", ["canteen_id"])
        op.create_index("ix_cqr_payments_status_created", "custom_qr_payments", ["status", "created_at"])
        op.create_index("ix_cqr_payments_student_created", "custom_qr_payments", ["student_id", "created_at"])
        op.create_index("ix_cqr_payments_canteen_status", "custom_qr_payments", ["canteen_id", "status"])
        op.create_index("ix_cqr_payments_provider_tx", "custom_qr_payments", ["provider_transaction_reference"])
        op.create_index("ix_cqr_payments_qr_ref", "custom_qr_payments", ["qr_reference"])

    if not insp.has_table("custom_qr_payment_attempts"):
        op.create_table(
            "custom_qr_payment_attempts",
            _uuid_col("id"),
            sa.Column("custom_qr_payment_id", sa.UUID(), sa.ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False),
            sa.Column("order_id", sa.UUID(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("attempt_number", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("merchant_attempt_reference", sa.String(140), nullable=False),
            sa.Column("idempotency_key", sa.String(140), nullable=True),
            sa.Column("provider_name", sa.String(64), nullable=False, server_default="unconfigured"),
            sa.Column("provider_payment_reference", sa.String(160), nullable=True),
            sa.Column("provider_transaction_reference", sa.String(160), nullable=True),
            sa.Column("qr_reference", sa.String(160), nullable=True),
            sa.Column("qr_payload", sa.Text(), nullable=True),
            sa.Column("qr_image_url", sa.Text(), nullable=True),
            sa.Column("qr_format", sa.String(32), nullable=True),
            sa.Column("amount", money_type, nullable=False),
            sa.Column("currency", sa.String(8), nullable=False, server_default="INR"),
            sa.Column("status", sa.String(32), nullable=False, server_default="CREATED"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true") if dialect == "postgresql" else "1"),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("failure_code", sa.String(64), nullable=True),
            sa.Column("failure_reason", sa.String(255), nullable=True),
            sa.Column("provider_response_sanitized", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("custom_qr_payment_id", "attempt_number", name="uq_cqr_attempt_num"),
            sa.UniqueConstraint("merchant_attempt_reference", name="uq_cqr_attempt_merchant_ref"),
            sa.UniqueConstraint("idempotency_key", name="uq_cqr_attempt_idem_key"),
        )
        op.create_index("ix_cqr_attempts_payment_id", "custom_qr_payment_attempts", ["custom_qr_payment_id"])
        op.create_index("ix_cqr_attempts_order_id", "custom_qr_payment_attempts", ["order_id"])
        op.create_index("ix_cqr_attempts_payment_active", "custom_qr_payment_attempts", ["custom_qr_payment_id", "is_active"])
        op.create_index("ix_cqr_attempts_qr_ref", "custom_qr_payment_attempts", ["qr_reference"])
        op.create_index("ix_cqr_attempts_expires", "custom_qr_payment_attempts", ["status", "expires_at"])

    if not insp.has_table("custom_qr_transactions"):
        op.create_table(
            "custom_qr_transactions",
            _uuid_col("id"),
            sa.Column("custom_qr_payment_id", sa.UUID(), sa.ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False),
            sa.Column("attempt_id", sa.UUID(), sa.ForeignKey("custom_qr_payment_attempts.id", ondelete="SET NULL"), nullable=True),
            sa.Column("order_id", sa.UUID(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("transaction_type", sa.String(48), nullable=False),
            sa.Column("amount", money_type, nullable=False),
            sa.Column("currency", sa.String(8), nullable=False, server_default="INR"),
            sa.Column("status", sa.String(32), nullable=False),
            sa.Column("merchant_reference", sa.String(140), nullable=True),
            sa.Column("provider_transaction_reference", sa.String(160), nullable=True),
            sa.Column("source", sa.String(48), nullable=False, server_default="system"),
            sa.Column("raw_summary_sanitized", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_cqr_tx_payment_id", "custom_qr_transactions", ["custom_qr_payment_id"])
        op.create_index("ix_cqr_tx_order_id", "custom_qr_transactions", ["order_id"])
        op.create_index("ix_cqr_tx_payment_created", "custom_qr_transactions", ["custom_qr_payment_id", "created_at"])
        op.create_index("ix_cqr_tx_provider_ref", "custom_qr_transactions", ["provider_transaction_reference"])

    if not insp.has_table("custom_qr_webhook_events"):
        op.create_table(
            "custom_qr_webhook_events",
            _uuid_col("id"),
            sa.Column("provider_name", sa.String(64), nullable=False, server_default="unconfigured"),
            sa.Column("event_id", sa.String(180), nullable=False),
            sa.Column("event_type", sa.String(120), nullable=False, server_default="unknown"),
            sa.Column("custom_qr_payment_id", sa.UUID(), sa.ForeignKey("custom_qr_payments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("merchant_reference", sa.String(140), nullable=True),
            sa.Column("provider_transaction_reference", sa.String(160), nullable=True),
            sa.Column("signature_header_present", sa.Boolean(), nullable=False, server_default=sa.text("false") if dialect == "postgresql" else "0"),
            sa.Column("signature_verified", sa.Boolean(), nullable=False, server_default=sa.text("false") if dialect == "postgresql" else "0"),
            sa.Column("replay_check_passed", sa.Boolean(), nullable=False, server_default=sa.text("false") if dialect == "postgresql" else "0"),
            sa.Column("processed", sa.Boolean(), nullable=False, server_default=sa.text("false") if dialect == "postgresql" else "0"),
            sa.Column("processing_status", sa.String(32), nullable=False, server_default="RECEIVED"),
            sa.Column("processing_error", sa.Text(), nullable=True),
            sa.Column("request_ip", sa.String(64), nullable=True),
            sa.Column("payload_sha256", sa.String(64), nullable=True),
            sa.Column("payload_sanitized", sa.JSON(), nullable=False),
            sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("provider_name", "event_id", name="uq_cqr_webhook_provider_event_id"),
        )
        op.create_index("ix_cqr_webhook_payment_id", "custom_qr_webhook_events", ["custom_qr_payment_id"])
        op.create_index("ix_cqr_webhook_merchant_ref", "custom_qr_webhook_events", ["merchant_reference"])
        op.create_index("ix_cqr_webhook_processed_created", "custom_qr_webhook_events", ["processed", "created_at"])

    if not insp.has_table("custom_qr_refunds"):
        op.create_table(
            "custom_qr_refunds",
            _uuid_col("id"),
            sa.Column("custom_qr_payment_id", sa.UUID(), sa.ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False),
            sa.Column("order_id", sa.UUID(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("refund_reference", sa.String(140), nullable=False),
            sa.Column("provider_refund_reference", sa.String(160), nullable=True),
            sa.Column("amount", money_type, nullable=False),
            sa.Column("currency", sa.String(8), nullable=False, server_default="INR"),
            sa.Column("reason", sa.String(255), nullable=False),
            sa.Column("status", sa.String(32), nullable=False, server_default="REFUND_PENDING"),
            sa.Column("initiated_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("failure_reason", sa.String(255), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("provider_response_sanitized", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("refund_reference", name="uq_cqr_refund_ref"),
            sa.UniqueConstraint("provider_refund_reference", name="uq_cqr_prov_refund_ref"),
            sa.CheckConstraint("amount > 0", name="ck_cqr_refund_amount_positive"),
        )
        op.create_index("ix_cqr_refunds_payment_id", "custom_qr_refunds", ["custom_qr_payment_id"])
        op.create_index("ix_cqr_refunds_order_id", "custom_qr_refunds", ["order_id"])
        op.create_index("ix_cqr_refunds_payment_status", "custom_qr_refunds", ["custom_qr_payment_id", "status"])

    if not insp.has_table("custom_qr_settlements"):
        op.create_table(
            "custom_qr_settlements",
            _uuid_col("id"),
            sa.Column("provider_name", sa.String(64), nullable=False, server_default="unconfigured"),
            sa.Column("settlement_reference", sa.String(160), nullable=False),
            sa.Column("settlement_date", sa.Date(), nullable=False),
            sa.Column("gross_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("fee_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("tax_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("net_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("currency", sa.String(8), nullable=False, server_default="INR"),
            sa.Column("transaction_count", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"),
            sa.Column("utr_reference", sa.String(120), nullable=True),
            sa.Column("details_sanitized", sa.JSON(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("provider_name", "settlement_reference", name="uq_cqr_settlement_ref"),
        )
        op.create_index("ix_cqr_settlements_date", "custom_qr_settlements", ["settlement_date"])

    if not insp.has_table("custom_qr_reconciliations"):
        op.create_table(
            "custom_qr_reconciliations",
            _uuid_col("id"),
            sa.Column("custom_qr_payment_id", sa.UUID(), sa.ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False),
            sa.Column("order_id", sa.UUID(), sa.ForeignKey("orders.id", ondelete="CASCADE"), nullable=False),
            sa.Column("settlement_id", sa.UUID(), sa.ForeignKey("custom_qr_settlements.id", ondelete="SET NULL"), nullable=True),
            sa.Column("expected_amount", money_type, nullable=False),
            sa.Column("provider_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("settled_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("discrepancy_amount", money_type, nullable=False, server_default="0.00"),
            sa.Column("currency", sa.String(8), nullable=False, server_default="INR"),
            sa.Column("status", sa.String(32), nullable=False, server_default="PENDING"),
            sa.Column("discrepancy_type", sa.String(48), nullable=False, server_default="none"),
            sa.Column("provider_status", sa.String(48), nullable=True),
            sa.Column("provider_transaction_reference", sa.String(160), nullable=True),
            sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("reconciled_by_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("custom_qr_payment_id", name="uq_cqr_reconcil_payment"),
        )
        op.create_index("ix_cqr_reconcil_payment_id", "custom_qr_reconciliations", ["custom_qr_payment_id"])
        op.create_index("ix_cqr_reconcil_order_id", "custom_qr_reconciliations", ["order_id"])
        op.create_index("ix_cqr_reconcil_status", "custom_qr_reconciliations", ["status", "discrepancy_type"])

    if not insp.has_table("custom_qr_payment_audit_logs"):
        op.create_table(
            "custom_qr_payment_audit_logs",
            _uuid_col("id"),
            sa.Column("custom_qr_payment_id", sa.UUID(), sa.ForeignKey("custom_qr_payments.id", ondelete="SET NULL"), nullable=True),
            sa.Column("order_id", sa.UUID(), sa.ForeignKey("orders.id", ondelete="SET NULL"), nullable=True),
            sa.Column("actor_user_id", sa.UUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("actor_role", sa.String(64), nullable=True),
            sa.Column("action", sa.String(120), nullable=False),
            sa.Column("previous_status", sa.String(32), nullable=True),
            sa.Column("new_status", sa.String(32), nullable=True),
            sa.Column("ip_address", sa.String(64), nullable=True),
            sa.Column("details_sanitized", sa.JSON(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_cqr_audit_payment_id", "custom_qr_payment_audit_logs", ["custom_qr_payment_id"])
        op.create_index("ix_cqr_audit_order_id", "custom_qr_payment_audit_logs", ["order_id"])
        op.create_index("ix_cqr_audit_payment_created", "custom_qr_payment_audit_logs", ["custom_qr_payment_id", "created_at"])
        op.create_index("ix_cqr_audit_action_created", "custom_qr_payment_audit_logs", ["action", "created_at"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    for tbl in (
        "custom_qr_payment_audit_logs",
        "custom_qr_reconciliations",
        "custom_qr_settlements",
        "custom_qr_refunds",
        "custom_qr_webhook_events",
        "custom_qr_transactions",
        "custom_qr_payment_attempts",
        "custom_qr_payments",
    ):
        if insp.has_table(tbl):
            op.drop_table(tbl)

