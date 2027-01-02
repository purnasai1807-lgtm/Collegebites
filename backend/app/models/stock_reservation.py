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
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Money, TimestampMixin, UUIDPrimaryKeyMixin, utc_now


class StockReservation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "stock_reservations"
    __table_args__ = (
        Index("ix_stock_res_status_expires", "status", "expires_at"),
        Index("ix_stock_res_canteen_status", "canteen_id", "status"),
    )

    reservation_code: Mapped[str] = mapped_column(String(48), nullable=False, unique=True, index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    guest_session_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    canteen_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canteens.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RESERVED", index=True)
    payment_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    confirmed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)

    items: Mapped[list["ReservationItem"]] = relationship(
        back_populates="reservation", cascade="all, delete-orphan"
    )


class ReservationItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "reservation_items"
    __table_args__ = (
        UniqueConstraint("reservation_id", "food_item_id", name="uq_reservation_item_per_food"),
        CheckConstraint("quantity > 0", name="ck_reservation_items_qty_pos"),
    )

    reservation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("stock_reservations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    food_item_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("food_items.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    item_name: Mapped[str] = mapped_column(String(160), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Money, nullable=False, default=Decimal("0.00"))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="RESERVED", index=True)
    deducted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    reservation: Mapped["StockReservation"] = relationship(back_populates="items")


class RefundTransaction(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    __tablename__ = "refund_transactions"
    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_refund_transactions_amount_nonneg"),
        Index("ix_refund_tx_status_retry", "status", "next_retry_at"),
        Index("ix_refund_tx_canteen_status", "canteen_id", "status"),
        Index("ix_refund_tx_order_payment", "order_id", "original_provider_payment_id"),
    )

    refund_reference: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True, index=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("payments.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reservation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("stock_reservations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    canteen_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canteens.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False, default="razorpay")
    refund_method: Mapped[str] = mapped_column(String(32), nullable=False, default="razorpay", server_default="razorpay")
    wallet_transaction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("wallet_transactions.id", ondelete="SET NULL"), nullable=True, unique=True
    )
    is_partial: Mapped[bool] = mapped_column(
        default=False, server_default="false", nullable=False
    )
    original_provider_payment_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    provider_refund_id: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, unique=True)
    amount: Mapped[Decimal] = mapped_column(Money, nullable=False)
    currency: Mapped[str] = mapped_column(String(10), nullable=False, default="INR")
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="REFUND_PENDING", index=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=5, server_default="5")
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    initiated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    gateway_response_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    initiated_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class OrderPaymentEvent(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "order_payment_events"
    __table_args__ = (
        Index("ix_order_payment_events_order_created", "order_id", "created_at"),
    )

    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    payment_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("payments.id", ondelete="SET NULL"), nullable=True
    )
    reservation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("stock_reservations.id", ondelete="SET NULL"), nullable=True
    )
    refund_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("refund_transactions.id", ondelete="SET NULL"), nullable=True
    )
    canteen_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("canteens.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(48), nullable=False)
    status_before: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    status_after: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    external_reference: Mapped[Optional[str]] = mapped_column(String(120), nullable=True, index=True)
    details_json: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now(), index=True
    )


class InventoryTransaction(Base, UUIDPrimaryKeyMixin):
    __tablename__ = "inventory_transactions"
    __table_args__ = (
        Index("ix_inv_tx_canteen_created", "canteen_id", "created_at"),
        Index("ix_inv_tx_food_created", "food_item_id", "created_at"),
    )

    canteen_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("canteens.id", ondelete="CASCADE"), nullable=False, index=True
    )
    food_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("food_items.id", ondelete="SET NULL"), nullable=True, index=True
    )
    inventory_item_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("inventory_items.id", ondelete="SET NULL"), nullable=True, index=True
    )
    order_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    reservation_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("stock_reservations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    transaction_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    quantity_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_before: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stock_after: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reserved_before: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    reserved_after: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    notes: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, server_default=func.now(), index=True
    )
