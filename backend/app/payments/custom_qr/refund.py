"""Capability-gated refund handling for Custom Dynamic UPI QR payments.

Never claims refunds are available unless the active provider explicitly supports AND enables them.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.custom_qr import CustomQRPayment, CustomQRRefund
from app.models.order import Order
from app.payments.core.audit import record_custom_qr_audit
from app.payments.core.idempotency import generate_refund_reference
from app.payments.core.repository import get_order_locked, get_payment_by_id, record_transaction
from app.payments.core.service import notify_custom_qr_event
from app.payments.core.status_machine import assert_valid_transition
from app.payments.custom_qr.errors import (
    CustomQRError,
    CustomQRRefundUnavailableError,
    CustomQRVerificationError,
)
from app.payments.custom_qr.provider import CustomQRProvider, get_custom_qr_provider
from app.payments.custom_qr.types import CustomQRPaymentStatus, InitiateRefundRequest


def initiate_custom_qr_refund(
    db: Session,
    *,
    payment_id: UUID,
    amount: Optional[Decimal],
    reason: str,
    actor_user_id: UUID,
    actor_role: Optional[str] = None,
    provider: Optional[CustomQRProvider] = None,
) -> CustomQRRefund:
    active_provider = provider or get_custom_qr_provider()
    if not (active_provider.supports_refunds and (settings.CUSTOM_QR_SUPPORTS_REFUNDS or active_provider.provider_name == "dev_mock")):
        raise CustomQRRefundUnavailableError()

    payment = get_payment_by_id(db, payment_id, for_update=True)
    if not payment:
        raise CustomQRError("Custom QR payment not found.", code="not_found", http_status=404)
    if payment.status not in ("SUCCESS", "REFUND_PENDING"):
        raise CustomQRVerificationError(
            f"Only verified successful payments can be refunded (current status: {payment.status})."
        )
    if not payment.provider_transaction_reference:
        raise CustomQRVerificationError("Missing provider transaction reference; refund cannot proceed.")

    order = get_order_locked(db, payment.order_id)
    if not order:
        raise CustomQRError("Associated order not found.", code="not_found", http_status=404)

    refundable = (payment.amount - payment.refunded_amount).quantize(Decimal("0.01"))
    refund_amt = (amount if amount is not None else refundable).quantize(Decimal("0.01"))
    if refund_amt <= Decimal("0.00") or refund_amt > refundable:
        raise CustomQRVerificationError(f"Invalid refund amount ₹{refund_amt:.2f}. Refundable balance: ₹{refundable:.2f}.")

    refund_ref = generate_refund_reference(order.order_number)
    prev_status = payment.status
    payment.status = assert_valid_transition(prev_status, "REFUND_PENDING")
    payment.refund_status = "REFUND_PENDING"

    refund_row = CustomQRRefund(
        custom_qr_payment_id=payment.id,
        order_id=order.id,
        refund_reference=refund_ref,
        amount=refund_amt,
        currency=payment.currency,
        reason=reason.strip()[:255],
        status="REFUND_PENDING",
        initiated_by_user_id=actor_user_id,
    )
    db.add(refund_row)
    db.flush()

    notify_custom_qr_event(
        db,
        order,
        event_type="custom_qr_refund_initiated",
        title=f"Refund Initiated • {order.order_number}",
        message=f"A refund of ₹{refund_amt:.2f} has been initiated for your order.",
        priority="normal",
    )

    resp = active_provider.initiate_refund(
        InitiateRefundRequest(
            refund_reference=refund_ref,
            merchant_reference=payment.merchant_reference,
            provider_transaction_reference=payment.provider_transaction_reference,
            amount=refund_amt,
            currency=payment.currency,
            reason=refund_row.reason,
        )
    )

    refund_row.provider_refund_reference = resp.provider_refund_reference
    refund_row.provider_response_sanitized = resp.raw_sanitized

    if resp.status == CustomQRPaymentStatus.REFUNDED:
        refund_row.status = "REFUNDED"
        refund_row.completed_at = resp.completed_at or datetime.now(timezone.utc)
        payment.refunded_amount = (payment.refunded_amount + refund_amt).quantize(Decimal("0.01"))
        if payment.refunded_amount >= payment.amount:
            payment.status = assert_valid_transition(payment.status, "REFUNDED")
            payment.refund_status = "REFUNDED"
        else:
            payment.status = assert_valid_transition(payment.status, "REVIEW_REQUIRED")
            payment.refund_status = "PARTIALLY_REFUNDED"
        notify_custom_qr_event(
            db,
            order,
            event_type="custom_qr_refund_completed",
            title=f"Refund Completed • {order.order_number}",
            message=f"Your refund of ₹{refund_amt:.2f} has been processed.",
            priority="normal",
        )
    elif resp.status == CustomQRPaymentStatus.FAILED:
        refund_row.status = "FAILED"
        refund_row.failure_reason = resp.failure_reason
        payment.refund_status = "FAILED"
        payment.status = assert_valid_transition(payment.status, "REVIEW_REQUIRED")

    record_transaction(
        db,
        payment=payment,
        transaction_type="refund",
        status=refund_row.status,
        source="staff",
        amount=refund_amt,
        provider_transaction_reference=resp.provider_refund_reference,
        raw_summary_sanitized=resp.raw_sanitized,
    )
    record_custom_qr_audit(
        db,
        action="refund.initiated",
        custom_qr_payment_id=payment.id,
        order_id=order.id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        previous_status=prev_status,
        new_status=payment.status,
        details={"refund_reference": refund_ref, "amount": str(refund_amt), "refund_status": refund_row.status},
    )
    db.commit()
    return refund_row

