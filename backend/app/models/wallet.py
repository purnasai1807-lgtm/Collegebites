import uuid
from datetime import datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, Money, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class Wallet(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Spend-only INR monetary wallet for logged-in users (separate from MealPlan & LoyaltyAccount)."""

    __tablename__ = "wallets"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_wallets_user_id"),
        CheckConstraint("balance >= 0", name="ck_wallets_balance_non_negative"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    balance: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")


class WalletTransaction(Base, UUIDPrimaryKeyMixin):
    """Append-only wallet ledger entry. Every credit/debit has a globally unique reference."""

    __tablename__ = "wallet_transactions"
    __table_args__ = (
        UniqueConstraint("reference", name="uq_wallet_transactions_reference"),
        CheckConstraint("amount > 0", name="ck_wallet_tx_amount_positive"),
        CheckConstraint("balance_after >= 0", name="ck_wallet_tx_balance_after_non_negative"),
        CheckConstraint("entry_type IN ('topup', 'purchase', 'refund')", name="ck_wallet_tx_entry_type"),
        CheckConstraint("direction IN ('credit', 'debit')", name="ck_wallet_tx_direction"),
        Index("ix_wallet_tx_wallet_created", "wallet_id", "created_at"),
        Index("ix_wallet_tx_user_created", "user_id", "created_at"),
    )

    wallet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wallets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    entry_type: Mapped[str] = mapped_column(String(24), nullable=False)  # topup | purchase | refund
    direction: Mapped[str] = mapped_column(String(12), nullable=False)  # credit | debit
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    balance_before: Mapped[Optional[Decimal]] = mapped_column(Money, nullable=True)
    balance_after: Mapped[Decimal] = mapped_column(Money, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="COMPLETED", server_default="COMPLETED")
    reference: Mapped[str] = mapped_column(String(140), nullable=False)
    order_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"), index=True
    )
    payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("payments.id", ondelete="SET NULL"), index=True
    )
    description: Mapped[Optional[str]] = mapped_column(String(255))
    metadata_json: Mapped[Optional[dict]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )


class WalletTopup(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Razorpay-backed wallet top-up intent. Credited only after server verification."""

    __tablename__ = "wallet_topups"
    __table_args__ = (
        UniqueConstraint("razorpay_order_id", name="uq_wallet_topups_rzp_order_id"),
        UniqueConstraint("razorpay_payment_id", name="uq_wallet_topups_rzp_payment_id"),
        CheckConstraint("amount > 0", name="ck_wallet_topups_amount_positive"),
        Index("ix_wallet_topups_user_created", "user_id", "created_at"),
    )

    wallet_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("wallets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="razorpay")
    razorpay_order_id: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    razorpay_payment_id: Mapped[Optional[str]] = mapped_column(String(120), index=True)
    provider_refund_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")  # PENDING | CONFIRMED | FAILED | REFUND_PROCESSING | REFUNDED
    failure_reason: Mapped[Optional[str]] = mapped_column(String(255))
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class PendingRefund(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Tracks exception refunds (oversell or canteen/kitchen rejection) and staff-flagged guest refunds."""

    __tablename__ = "pending_refunds"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_pending_refunds_idempotency_key"),
        CheckConstraint("amount > 0", name="ck_pending_refunds_amount_positive"),
        Index("ix_pending_refunds_status_created", "status", "created_at"),
        Index("ix_pending_refunds_order_id", "order_id"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False
    )
    payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("payments.id", ondelete="SET NULL")
    )
    custom_qr_payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("custom_qr_payments.id", ondelete="SET NULL")
    )
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="INR")
    refund_reason_code: Mapped[str] = mapped_column(
        String(40), nullable=False
    )  # oversell | kitchen_rejection
    refund_method: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # wallet | razorpay | custom_qr | manual_staff
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="PENDING"
    )  # PENDING | COMPLETED | FLAGGED_FOR_STAFF
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    provider_refund_id: Mapped[Optional[str]] = mapped_column(String(120))
    reason: Mapped[Optional[str]] = mapped_column(String(255))
    error_detail: Mapped[Optional[str]] = mapped_column(Text)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text)
    resolved_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
