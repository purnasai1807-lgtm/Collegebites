"""Database repository for Custom Dynamic UPI QR entities with row-level locking."""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from app.models.custom_qr import (
    CustomQRPayment,
    CustomQRPaymentAttempt,
    CustomQRPaymentAuditLog,
    CustomQRReconciliation,
    CustomQRRefund,
    CustomQRSettlement,
    CustomQRTransaction,
    CustomQRWebhookEvent,
)
from app.models.order import Order


def get_payment_by_id(db: Session, payment_id: UUID, *, for_update: bool = False) -> Optional[CustomQRPayment]:
    stmt = select(CustomQRPayment).where(CustomQRPayment.id == payment_id)
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def get_payment_by_order_id(db: Session, order_id: UUID, *, for_update: bool = False) -> Optional[CustomQRPayment]:
    stmt = select(CustomQRPayment).where(CustomQRPayment.order_id == order_id)
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def get_payment_by_reference(
    db: Session, reference: str, *, for_update: bool = False
) -> Optional[CustomQRPayment]:
    clean = (reference or "").strip()
    if not clean:
        return None
    stmt = select(CustomQRPayment).where(
        or_(
            CustomQRPayment.merchant_reference == clean,
            CustomQRPayment.provider_payment_reference == clean,
            CustomQRPayment.provider_transaction_reference == clean,
            CustomQRPayment.qr_reference == clean,
        )
    )
    if for_update:
        stmt = stmt.with_for_update()
    row = db.scalar(stmt)
    if row:
        return row
    att = db.scalar(
        select(CustomQRPaymentAttempt)
        .where(
            or_(
                CustomQRPaymentAttempt.merchant_attempt_reference == clean,
                CustomQRPaymentAttempt.provider_payment_reference == clean,
                CustomQRPaymentAttempt.qr_reference == clean,
            )
        )
        .order_by(desc(CustomQRPaymentAttempt.attempt_number))
    )
    if att:
        return get_payment_by_id(db, att.custom_qr_payment_id, for_update=for_update)
    return None


def get_payment_by_provider_tx(
    db: Session, provider_tx_ref: str, *, exclude_payment_id: Optional[UUID] = None
) -> Optional[CustomQRPayment]:
    clean = (provider_tx_ref or "").strip()
    if not clean:
        return None
    stmt = select(CustomQRPayment).where(CustomQRPayment.provider_transaction_reference == clean)
    if exclude_payment_id is not None:
        stmt = stmt.where(CustomQRPayment.id != exclude_payment_id)
    return db.scalar(stmt)


def get_active_attempt(
    db: Session, payment_id: UUID, *, for_update: bool = False
) -> Optional[CustomQRPaymentAttempt]:
    stmt = (
        select(CustomQRPaymentAttempt)
        .where(
            CustomQRPaymentAttempt.custom_qr_payment_id == payment_id,
            CustomQRPaymentAttempt.is_active.is_(True),
        )
        .order_by(desc(CustomQRPaymentAttempt.attempt_number))
    )
    if for_update:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def list_attempts(db: Session, payment_id: UUID) -> list[CustomQRPaymentAttempt]:
    return list(
        db.scalars(
            select(CustomQRPaymentAttempt)
            .where(CustomQRPaymentAttempt.custom_qr_payment_id == payment_id)
            .order_by(desc(CustomQRPaymentAttempt.attempt_number))
        ).all()
    )


def get_order_locked(db: Session, order_id: UUID) -> Optional[Order]:
    return db.scalar(select(Order).where(Order.id == order_id).with_for_update())


def get_order_by_number(db: Session, order_number: str) -> Optional[Order]:
    return db.scalar(select(Order).where(Order.order_number == order_number.strip()))


def record_transaction(
    db: Session,
    *,
    payment: CustomQRPayment,
    transaction_type: str,
    status: str,
    source: str,
    attempt_id: Optional[UUID] = None,
    amount=None,
    currency: Optional[str] = None,
    provider_transaction_reference: Optional[str] = None,
    raw_summary_sanitized: Optional[dict] = None,
) -> CustomQRTransaction:
    tx = CustomQRTransaction(
        custom_qr_payment_id=payment.id,
        attempt_id=attempt_id,
        order_id=payment.order_id,
        transaction_type=transaction_type,
        amount=amount if amount is not None else payment.amount,
        currency=currency or payment.currency,
        status=status,
        merchant_reference=payment.merchant_reference,
        provider_transaction_reference=provider_transaction_reference or payment.provider_transaction_reference,
        source=source,
        raw_summary_sanitized=raw_summary_sanitized or {},
    )
    db.add(tx)
    return tx


def get_webhook_event(db: Session, provider_name: str, event_id: str) -> Optional[CustomQRWebhookEvent]:
    return db.scalar(
        select(CustomQRWebhookEvent).where(
            CustomQRWebhookEvent.provider_name == provider_name,
            CustomQRWebhookEvent.event_id == event_id,
        )
    )


def list_payments_filtered(
    db: Session,
    *,
    canteen_id: Optional[UUID] = None,
    status: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> list[CustomQRPayment]:
    stmt = select(CustomQRPayment)
    if canteen_id is not None:
        stmt = stmt.where(CustomQRPayment.canteen_id == canteen_id)
    if status:
        stmt = stmt.where(CustomQRPayment.status == status.strip().upper())
    if search and search.strip():
        like = f"%{search.strip()}%"
        order_ids = select(Order.id).where(Order.order_number.ilike(like))
        stmt = stmt.where(
            or_(
                CustomQRPayment.merchant_reference.ilike(like),
                CustomQRPayment.provider_payment_reference.ilike(like),
                CustomQRPayment.provider_transaction_reference.ilike(like),
                CustomQRPayment.qr_reference.ilike(like),
                CustomQRPayment.order_id.in_(order_ids),
            )
        )
    return list(
        db.scalars(
            stmt.order_by(desc(CustomQRPayment.created_at)).offset(max(0, offset)).limit(max(1, min(500, limit)))
        ).all()
    )


def list_webhook_events(
    db: Session,
    *,
    limit: int = 100,
    processing_status: Optional[str] = None,
) -> list[CustomQRWebhookEvent]:
    stmt = select(CustomQRWebhookEvent)
    if processing_status:
        stmt = stmt.where(CustomQRWebhookEvent.processing_status == processing_status.strip().upper())
    return list(
        db.scalars(stmt.order_by(desc(CustomQRWebhookEvent.received_at)).limit(max(1, min(300, limit)))).all()
    )


def list_refunds(db: Session, *, payment_id: Optional[UUID] = None, limit: int = 100) -> list[CustomQRRefund]:
    stmt = select(CustomQRRefund)
    if payment_id:
        stmt = stmt.where(CustomQRRefund.custom_qr_payment_id == payment_id)
    return list(db.scalars(stmt.order_by(desc(CustomQRRefund.created_at)).limit(max(1, min(300, limit)))).all())


def list_settlements(db: Session, *, limit: int = 100) -> list[CustomQRSettlement]:
    return list(
        db.scalars(select(CustomQRSettlement).order_by(desc(CustomQRSettlement.settlement_date)).limit(max(1, min(300, limit)))).all()
    )


def list_reconciliations(
    db: Session, *, status: Optional[str] = None, limit: int = 100
) -> list[CustomQRReconciliation]:
    stmt = select(CustomQRReconciliation)
    if status:
        stmt = stmt.where(CustomQRReconciliation.status == status.strip().upper())
    return list(
        db.scalars(stmt.order_by(desc(CustomQRReconciliation.updated_at)).limit(max(1, min(300, limit)))).all()
    )


def list_audit_logs(
    db: Session, *, payment_id: Optional[UUID] = None, limit: int = 100
) -> list[CustomQRPaymentAuditLog]:
    stmt = select(CustomQRPaymentAuditLog)
    if payment_id:
        stmt = stmt.where(CustomQRPaymentAuditLog.custom_qr_payment_id == payment_id)
    return list(
        db.scalars(stmt.order_by(desc(CustomQRPaymentAuditLog.created_at)).limit(max(1, min(300, limit)))).all()
    )


def get_last_successful_payment_at(db: Session) -> Optional[datetime]:
    return db.scalar(
        select(CustomQRPayment.verified_at)
        .where(CustomQRPayment.status == "SUCCESS", CustomQRPayment.verified_at.is_not(None))
        .order_by(desc(CustomQRPayment.verified_at))
        .limit(1)
    )

