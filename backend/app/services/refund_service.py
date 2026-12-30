import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.integrations.razorpay_client import razorpay_gateway
from app.models.custom_qr import CustomQRPayment
from app.models.order import Order
from app.models.payment import Payment, PaymentTransaction
from app.models.wallet import PendingRefund
from app.services import security_service
from app.services.audit_service import record_audit_log
from app.services.wallet_service import credit_wallet

logger = logging.getLogger("collegebites.refund")


def _q2(val: Decimal | int | str) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"))


def issue_exception_refund_in_tx(
    db: Session,
    *,
    order: Order,
    amount: Decimal,
    reason_code: str,
    reason: str,
    payment: Optional[Payment] = None,
    custom_qr_payment: Optional[CustomQRPayment] = None,
    actor_user_id: Optional[UUID] = None,
) -> PendingRefund:
    """
    Create/execute an idempotent exception refund for the ONLY two approved cases:
    - `oversell`: verified online payment succeeded, but stock deduction failed.
    - `kitchen_rejection`: a paid order was rejected by the canteen or kitchen.

    Logged-in users receive an automatic wallet credit in the SAME DB transaction.
    Guests receive a PENDING `PendingRefund` record; call `dispatch_guest_pending_refund`
    AFTER committing so external gateway HTTP calls never hold DB row locks.
    """
    if reason_code not in ("oversell", "kitchen_rejection"):
        raise ValueError(f"Unsupported exception refund reason_code: {reason_code}")

    amt = _q2(amount)
    if amt <= Decimal("0.00"):
        raise HTTPException(status_code=400, detail="Refund amount must be positive")

    idem_key = f"refund:{reason_code}:{order.id}"
    existing = db.scalar(select(PendingRefund).where(PendingRefund.idempotency_key == idem_key))
    if existing:
        return existing

    # Prevent double-refunding an order across different reason codes
    any_prior = db.scalar(
        select(PendingRefund).where(
            PendingRefund.order_id == order.id,
            PendingRefund.status.in_(("PENDING", "COMPLETED", "FLAGGED_FOR_STAFF")),
        )
    )
    if any_prior:
        return any_prior

    now = datetime.now(timezone.utc)
    if order.customer_id is not None:
        # Logged-in user: credit wallet atomically in the same transaction
        wallet_ref = f"refund:{reason_code}:{order.id}"
        _wallet, _tx, _created = credit_wallet(
            db,
            user_id=order.customer_id,
            amount=amt,
            entry_type="refund",
            reference=wallet_ref,
            order_id=order.id,
            payment_id=payment.id if payment else None,
            description=f"Auto-refund for {order.order_number}: {reason}"[:255],
            metadata_json={"reason_code": reason_code, "order_number": order.order_number},
        )
        pr = PendingRefund(
            order_id=order.id,
            payment_id=payment.id if payment else None,
            custom_qr_payment_id=custom_qr_payment.id if custom_qr_payment else None,
            user_id=order.customer_id,
            amount=amt,
            currency="INR",
            refund_reason_code=reason_code,
            refund_method="wallet",
            status="COMPLETED",
            idempotency_key=idem_key,
            provider_refund_id=wallet_ref,
            reason=reason[:255],
            resolved_by_user_id=actor_user_id,
            resolved_at=now,
        )
        db.add(pr)
        if payment is not None:
            db.add(
                PaymentTransaction(
                    payment_id=payment.id,
                    order_id=order.id,
                    transaction_type="wallet_refund",
                    amount=amt,
                    status="REFUNDED",
                    external_reference=wallet_ref,
                    raw_summary={"reason_code": reason_code, "reason": reason},
                )
            )
        record_audit_log(
            db,
            action="refund.wallet_credited",
            entity_type="order",
            entity_id=order.order_number,
            actor_user_id=actor_user_id or order.customer_id,
            details={"reason_code": reason_code, "amount": str(amt), "reference": wallet_ref},
        )
        db.flush()
        return pr

    # Guest user: determine original payment method and queue external refund dispatch post-commit
    refund_method = "manual_staff"
    if payment is not None and payment.provider == "razorpay" and payment.provider_payment_id:
        refund_method = "razorpay"
    elif custom_qr_payment is not None and custom_qr_payment.provider_transaction_reference:
        refund_method = "custom_qr"

    pr = PendingRefund(
        order_id=order.id,
        payment_id=payment.id if payment else None,
        custom_qr_payment_id=custom_qr_payment.id if custom_qr_payment else None,
        user_id=None,
        amount=amt,
        currency="INR",
        refund_reason_code=reason_code,
        refund_method=refund_method,
        status="PENDING",
        idempotency_key=idem_key,
        reason=reason[:255],
    )
    db.add(pr)
    db.flush()
    record_audit_log(
        db,
        action="refund.guest_pending",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=actor_user_id,
        details={"reason_code": reason_code, "amount": str(amt), "refund_method": refund_method, "idempotency_key": idem_key},
    )
    return pr


def _flag_refund_for_staff(
    db: Session,
    pr: PendingRefund,
    order: Optional[Order],
    error_detail: str,
) -> PendingRefund:
    pr.status = "FLAGGED_FOR_STAFF"
    pr.refund_method = "manual_staff"
    pr.error_detail = error_detail[:1000]
    order_num = order.order_number if order else str(pr.order_id)
    security_service.create_security_alert(
        db,
        alert_type="guest_refund_required",
        severity="high",
        title=f"Guest refund flagged for staff: {order_num}",
        description=f"Automated refund of ₹{pr.amount:.2f} ({pr.refund_reason_code}) could not be completed automatically: {error_detail}",
        canteen_id=order.canteen_id if order else None,
        order_id=pr.order_id,
        metadata={"pending_refund_id": str(pr.id), "amount": str(pr.amount), "reason_code": pr.refund_reason_code},
        dedupe_minutes=60,
    )
    record_audit_log(
        db,
        action="refund.flagged_for_staff",
        entity_type="pending_refund",
        entity_id=str(pr.id),
        details={"order_number": order_num, "amount": str(pr.amount), "error": error_detail[:255]},
    )
    return pr


def dispatch_guest_pending_refund(db: Session, pending_refund_id: UUID) -> PendingRefund:
    """
    Attempt automated refund to a guest's original payment method AFTER the triggering DB transaction commits.
    If unsupported, unconfigured, or failed, marks the record FLAGGED_FOR_STAFF and alerts staff.
    """
    pr = db.get(PendingRefund, pending_refund_id)
    if not pr:
        raise HTTPException(status_code=404, detail="Pending refund record not found")
    if pr.status != "PENDING":
        return pr

    order = db.get(Order, pr.order_id)
    now = datetime.now(timezone.utc)

    if pr.refund_method == "razorpay" and pr.payment_id:
        payment = db.get(Payment, pr.payment_id)
        if not payment or not payment.provider_payment_id:
            _flag_refund_for_staff(db, pr, order, "Missing Razorpay payment ID for guest refund.")
            db.commit()
            db.refresh(pr)
            return pr
        amount_paise = int((pr.amount * 100).quantize(Decimal("1")))
        try:
            resp = razorpay_gateway.refund_payment(
                payment.provider_payment_id,
                amount_paise,
                notes={
                    "order_number": order.order_number if order else str(pr.order_id),
                    "reason_code": pr.refund_reason_code,
                    "idempotency_key": pr.idempotency_key,
                },
            )
            refund_id = str(resp.get("id") or "")
            pr.status = "COMPLETED"
            pr.provider_refund_id = refund_id or None
            pr.resolved_at = now
            pr.error_detail = None
            db.add(
                PaymentTransaction(
                    payment_id=payment.id,
                    order_id=pr.order_id,
                    transaction_type="gateway_refund",
                    amount=pr.amount,
                    status="REFUNDED",
                    external_reference=refund_id or pr.idempotency_key,
                    raw_summary={"reason_code": pr.refund_reason_code, "razorpay_refund": resp},
                )
            )
            record_audit_log(
                db,
                action="refund.guest_razorpay_completed",
                entity_type="pending_refund",
                entity_id=str(pr.id),
                details={"provider_refund_id": refund_id, "amount": str(pr.amount)},
            )
        except Exception as exc:
            logger.warning("Guest Razorpay refund failed for %s: %s", pr.id, exc)
            _flag_refund_for_staff(db, pr, order, str(exc))
        db.commit()
        db.refresh(pr)
        return pr

    if pr.refund_method == "custom_qr" and pr.custom_qr_payment_id:
        try:
            from app.payments.custom_qr.provider import get_custom_qr_provider
            from app.payments.custom_qr.refund import initiate_custom_qr_refund

            provider = get_custom_qr_provider()
            if not (provider.supports_refunds and settings.CUSTOM_QR_SUPPORTS_REFUNDS):
                _flag_refund_for_staff(
                    db,
                    pr,
                    order,
                    "Custom Dynamic UPI QR provider does not have automated refunds enabled.",
                )
            else:
                rf = initiate_custom_qr_refund(
                    db,
                    payment_id=pr.custom_qr_payment_id,
                    amount=pr.amount,
                    reason=pr.reason or pr.refund_reason_code,
                    actor_user_id=pr.resolved_by_user_id or UUID("00000000-0000-0000-0000-000000000000"),
                    actor_role="system",
                    provider=provider,
                )
                if rf.status == "REFUNDED":
                    pr.status = "COMPLETED"
                    pr.provider_refund_id = rf.provider_refund_reference or rf.refund_reference
                    pr.resolved_at = now
                else:
                    _flag_refund_for_staff(db, pr, order, f"Custom QR refund ended in status {rf.status}")
        except Exception as exc:
            logger.warning("Guest Custom QR refund failed for %s: %s", pr.id, exc)
            _flag_refund_for_staff(db, pr, order, str(exc))
        db.commit()
        db.refresh(pr)
        return pr

    _flag_refund_for_staff(
        db,
        pr,
        order,
        "Original payment method does not support automated guest refund; staff follow-up required.",
    )
    db.commit()
    db.refresh(pr)
    return pr


def list_pending_refunds(
    db: Session,
    *,
    status_filter: Optional[str] = None,
    limit: int = 100,
) -> list[dict]:
    stmt = select(PendingRefund).order_by(PendingRefund.created_at.desc()).limit(max(1, min(500, limit)))
    if status_filter:
        stmt = stmt.where(PendingRefund.status == status_filter.strip().upper())
    rows = list(db.scalars(stmt).all())
    order_ids = list({r.order_id for r in rows})
    order_nums = (
        {o.id: o.order_number for o in db.scalars(select(Order).where(Order.id.in_(order_ids))).all()}
        if order_ids
        else {}
    )
    return [
        {
            "id": str(r.id),
            "order_id": str(r.order_id),
            "order_number": order_nums.get(r.order_id),
            "payment_id": str(r.payment_id) if r.payment_id else None,
            "custom_qr_payment_id": str(r.custom_qr_payment_id) if r.custom_qr_payment_id else None,
            "user_id": str(r.user_id) if r.user_id else None,
            "amount": f"{r.amount:.2f}",
            "currency": r.currency,
            "refund_reason_code": r.refund_reason_code,
            "refund_method": r.refund_method,
            "status": r.status,
            "idempotency_key": r.idempotency_key,
            "provider_refund_id": r.provider_refund_id,
            "reason": r.reason,
            "error_detail": r.error_detail,
            "resolution_notes": r.resolution_notes,
            "resolved_by_user_id": str(r.resolved_by_user_id) if r.resolved_by_user_id else None,
            "resolved_at": r.resolved_at.isoformat() if r.resolved_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "updated_at": r.updated_at.isoformat() if r.updated_at else None,
        }
        for r in rows
    ]


def resolve_pending_refund(
    db: Session,
    *,
    refund_id: UUID,
    actor_user_id: UUID,
    resolution_notes: str,
    provider_refund_id: Optional[str] = None,
) -> PendingRefund:
    pr = db.scalar(select(PendingRefund).where(PendingRefund.id == refund_id).with_for_update())
    if not pr:
        raise HTTPException(status_code=404, detail="Pending refund record not found")
    if pr.status == "COMPLETED":
        return pr
    pr.status = "COMPLETED"
    pr.resolution_notes = resolution_notes.strip()[:500]
    if provider_refund_id and provider_refund_id.strip():
        pr.provider_refund_id = provider_refund_id.strip()[:120]
    pr.resolved_by_user_id = actor_user_id
    pr.resolved_at = datetime.now(timezone.utc)
    record_audit_log(
        db,
        action="refund.staff_resolved",
        entity_type="pending_refund",
        entity_id=str(pr.id),
        actor_user_id=actor_user_id,
        details={"resolution_notes": pr.resolution_notes, "provider_refund_id": pr.provider_refund_id},
    )
    db.commit()
    db.refresh(pr)
    return pr
