"""Independent SQLAlchemy models for the Custom Dynamic UPI QR payment system.

Completely separate from Razorpay tables (`payments`, `payment_transactions`,
`payment_webhook_events`, `payment_reconciliation`).
Zero Razorpay records are modified, migrated, or touched by these entities.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Money, TimestampMixin, UUIDPrimaryKeyMixin


class CustomQRPayment(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Primary aggregate representing one order's Custom Dynamic UPI QR payment."""

    __tablename__ = "custom_qr_payments"
    __table_args__ = (
        UniqueConstraint("order_id", name="uq_cqr_payments_order"),
        UniqueConstraint("merchant_reference", name="uq_cqr_payments_merchant_ref"),
        UniqueConstraint("idempotency_key", name="uq_cqr_payments_idem_key"),
        CheckConstraint("amount > 0", name="ck_cqr_payments_amount_positive"),
        Index("ix_cqr_payments_status_created", "status", "created_at"),
        Index("ix_cqr_payments_student_created", "student_id", "created_at"),
        Index("ix_cqr_payments_canteen_status", "canteen_id", "status"),
        Index("ix_cqr_payments_provider_tx", "provider_transaction_reference"),
        Index("ix_cqr_payments_qr_ref", "qr_reference"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    student_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    canteen_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canteens.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False, default="unconfigured")
    environment: Mapped[str] = mapped_column(String(16), nullable=False, default="sandbox")
    merchant_id: Mapped[Optional[str]] = mapped_column(String(120))
    merchant_reference: Mapped[str] = mapped_column(String(120), nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(140))
    provider_payment_reference: Mapped[Optional[str]] = mapped_column(String(160), unique=True)
    provider_transaction_reference: Mapped[Optional[str]] = mapped_column(String(160), unique=True)
    qr_reference: Mapped[Optional[str]] = mapped_column(String(160), unique=True)
    qr_payload: Mapped[Optional[str]] = mapped_column(Text)
    qr_image_url: Mapped[Optional[str]] = mapped_column(Text)
    qr_format: Mapped[Optional[str]] = mapped_column(String(32))  # upi_intent | qr_image_url | base64_png | svg
    single_use: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="CREATED"
    )  # CREATED|PENDING|PROCESSING|SUCCESS|FAILED|EXPIRED|CANCELLED|REFUND_PENDING|REFUNDED|REVIEW_REQUIRED
    refund_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="NONE"
    )  # NONE|REFUND_PENDING|PARTIALLY_REFUNDED|REFUNDED|FAILED|UNAVAILABLE
    refunded_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[Optional[str]] = mapped_column(String(64))
    failure_reason: Mapped[Optional[str]] = mapped_column(String(255))
    review_reason: Mapped[Optional[str]] = mapped_column(String(255))
    provider_metadata: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)


class CustomQRPaymentAttempt(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Individual dynamic QR generation / payment attempt for an order."""

    __tablename__ = "custom_qr_payment_attempts"
    __table_args__ = (
        UniqueConstraint("custom_qr_payment_id", "attempt_number", name="uq_cqr_attempt_num"),
        UniqueConstraint("merchant_attempt_reference", name="uq_cqr_attempt_merchant_ref"),
        Index("ix_cqr_attempts_payment_active", "custom_qr_payment_id", "is_active"),
        Index("ix_cqr_attempts_qr_ref", "qr_reference"),
        Index("ix_cqr_attempts_expires", "status", "expires_at"),
    )

    custom_qr_payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    merchant_attempt_reference: Mapped[str] = mapped_column(String(140), nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(140), unique=True)
    provider_name: Mapped[str] = mapped_column(String(64), nullable=False, default="unconfigured")
    provider_payment_reference: Mapped[Optional[str]] = mapped_column(String(160))
    provider_transaction_reference: Mapped[Optional[str]] = mapped_column(String(160))
    qr_reference: Mapped[Optional[str]] = mapped_column(String(160))
    qr_payload: Mapped[Optional[str]] = mapped_column(Text)
    qr_image_url: Mapped[Optional[str]] = mapped_column(Text)
    qr_format: Mapped[Optional[str]] = mapped_column(String(32))
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="CREATED")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[Optional[str]] = mapped_column(String(64))
    failure_reason: Mapped[Optional[str]] = mapped_column(String(255))
    provider_response_sanitized: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)


class CustomQRTransaction(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable ledger of every Custom Dynamic QR financial/state event."""

    __tablename__ = "custom_qr_transactions"
    __table_args__ = (
        Index("ix_cqr_tx_payment_created", "custom_qr_payment_id", "created_at"),
        Index("ix_cqr_tx_provider_ref", "provider_transaction_reference"),
    )

    custom_qr_payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    attempt_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("custom_qr_payment_attempts.id", ondelete="SET NULL"), nullable=True
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_type: Mapped[str] = mapped_column(
        String(48), nullable=False
    )  # qr_generate | status_check | webhook_update | verify_success | fail | expire | cancel | refund | late_payment | mismatch
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    merchant_reference: Mapped[Optional[str]] = mapped_column(String(140))
    provider_transaction_reference: Mapped[Optional[str]] = mapped_column(String(160))
    source: Mapped[str] = mapped_column(String(48), nullable=False, default="system")  # api | webhook | reconcile | staff | student
    raw_summary_sanitized: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)


class CustomQRWebhookEvent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Durable, idempotent log of every callback received on /api/webhooks/custom-qr."""

    __tablename__ = "custom_qr_webhook_events"
    __table_args__ = (
        UniqueConstraint("provider_name", "event_id", name="uq_cqr_webhook_provider_event_id"),
        Index("ix_cqr_webhook_processed_created", "processed", "created_at"),
    )

    provider_name: Mapped[str] = mapped_column(String(64), nullable=False, default="unconfigured")
    event_id: Mapped[str] = mapped_column(String(180), nullable=False)
    event_type: Mapped[str] = mapped_column(String(120), nullable=False, default="unknown")
    custom_qr_payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("custom_qr_payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    merchant_reference: Mapped[Optional[str]] = mapped_column(String(140), index=True)
    provider_transaction_reference: Mapped[Optional[str]] = mapped_column(String(160))
    signature_header_present: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    signature_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    replay_check_passed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    processed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    processing_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="RECEIVED"
    )  # RECEIVED | PROCESSED | DUPLICATE | REJECTED_SIGNATURE | REJECTED_REPLAY | FAILED
    processing_error: Mapped[Optional[str]] = mapped_column(Text)
    request_ip: Mapped[Optional[str]] = mapped_column(String(64))
    payload_sha256: Mapped[Optional[str]] = mapped_column(String(64))
    payload_sanitized: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class CustomQRRefund(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Capability-gated refund tracking for Custom Dynamic UPI QR payments."""

    __tablename__ = "custom_qr_refunds"
    __table_args__ = (
        UniqueConstraint("refund_reference", name="uq_cqr_refund_ref"),
        CheckConstraint("amount > 0", name="ck_cqr_refund_amount_positive"),
        Index("ix_cqr_refunds_payment_status", "custom_qr_payment_id", "status"),
    )

    custom_qr_payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    refund_reference: Mapped[str] = mapped_column(String(140), nullable=False)
    provider_refund_reference: Mapped[Optional[str]] = mapped_column(String(160), unique=True)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="REFUND_PENDING"
    )  # REFUND_PENDING | REFUNDED | FAILED | REVIEW_REQUIRED
    initiated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    failure_reason: Mapped[Optional[str]] = mapped_column(String(255))
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    provider_response_sanitized: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)


class CustomQRSettlement(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Settlement batch / line report records fetched from the custom QR provider."""

    __tablename__ = "custom_qr_settlements"
    __table_args__ = (
        UniqueConstraint("provider_name", "settlement_reference", name="uq_cqr_settlement_ref"),
        Index("ix_cqr_settlements_date", "settlement_date"),
    )

    provider_name: Mapped[str] = mapped_column(String(64), nullable=False, default="unconfigured")
    settlement_reference: Mapped[str] = mapped_column(String(160), nullable=False)
    settlement_date: Mapped[date] = mapped_column(Date, nullable=False)
    gross_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    fee_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    tax_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    net_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    transaction_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")  # PENDING | SETTLED | DISCREPANCY
    utr_reference: Mapped[Optional[str]] = mapped_column(String(120))
    details_sanitized: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)


class CustomQRReconciliation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Reconciliation & discrepancy records for Custom Dynamic UPI QR payments."""

    __tablename__ = "custom_qr_reconciliations"
    __table_args__ = (
        UniqueConstraint("custom_qr_payment_id", name="uq_cqr_reconcil_payment"),
        Index("ix_cqr_reconcil_status", "status", "discrepancy_type"),
    )

    custom_qr_payment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("custom_qr_payments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    settlement_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("custom_qr_settlements.id", ondelete="SET NULL"), nullable=True
    )
    expected_amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    provider_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    settled_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    discrepancy_amount: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING"
    )  # MATCHED | DISCREPANCY | PENDING | REVIEW_REQUIRED | FAILED
    discrepancy_type: Mapped[str] = mapped_column(
        String(48), nullable=False, default="none"
    )  # none | amount_mismatch | currency_mismatch | duplicate_tx | missing_webhook | late_payment | settlement_mismatch | refund_mismatch | provider_unavailable
    provider_status: Mapped[Optional[str]] = mapped_column(String(48))
    provider_transaction_reference: Mapped[Optional[str]] = mapped_column(String(160))
    reconciled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    reconciled_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(Text)


class CustomQRPaymentAuditLog(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Dedicated append-only audit trail for every Custom Dynamic UPI QR action."""

    __tablename__ = "custom_qr_payment_audit_logs"
    __table_args__ = (
        Index("ix_cqr_audit_payment_created", "custom_qr_payment_id", "created_at"),
        Index("ix_cqr_audit_action_created", "action", "created_at"),
    )

    custom_qr_payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("custom_qr_payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    order_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    actor_role: Mapped[Optional[str]] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(120), nullable=False)
    previous_status: Mapped[Optional[str]] = mapped_column(String(32))
    new_status: Mapped[Optional[str]] = mapped_column(String(32))
    ip_address: Mapped[Optional[str]] = mapped_column(String(64))
    details_sanitized: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

