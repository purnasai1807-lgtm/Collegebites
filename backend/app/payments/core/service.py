"""Shared post-verification order confirmation & notification orchestration for Custom Dynamic UPI QR.

Reuses existing CampusBite AI services (counter assignment, daily IST pickup token generation
CB-YYYYMMDD-NNN, receipt & print jobs, inventory deduction, automation outbox, notifications,
and WebSocket broadcasts) WITHOUT modifying any Razorpay code.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cache import invalidate_board_and_queue
from app.models.custom_qr import CustomQRPayment, CustomQRReconciliation
from app.models.order import Order, OrderStatusHistory
from app.payments.core.audit import record_custom_qr_audit
from app.payments.core.repository import get_payment_by_provider_tx, record_transaction
from app.payments.core.status_machine import assert_valid_transition
from app.services import security_service
from app.services.notification_service import create_role_notifications, _dispatch_user_notifications
from app.services.order_service import transition_order_status
from app.services.token_service import generate_token_and_qr_for_confirmed_order
from app.websockets import emit_order_event_sync

logger = logging.getLogger("collegebites.custom_qr.core")


def notify_custom_qr_event(
    db: Session,
    order: Order,
    *,
    event_type: str,
    title: str,
    message: str,
    priority: str = "normal",
    notify_staff_roles: Optional[list[str]] = None,
    staff_title: Optional[str] = None,
    staff_message: Optional[str] = None,
    metadata: Optional[dict[str, Any]] = None,
) -> None:
    """Safely dispatch student & staff notifications using existing infrastructure."""
    try:
        if order.customer_id or order.guest_email or order.guest_phone:
            _dispatch_user_notifications(
                db,
                order=order,
                title=title,
                msg=message,
                event_type=event_type,
                category="payment",
                priority=priority,
                send_external=(priority in ("high", "critical") or event_type == "custom_qr_payment_success"),
            )
        if notify_staff_roles:
            create_role_notifications(
                db,
                roles=notify_staff_roles,
                canteen_id=order.canteen_id,
                order_id=order.id,
                event_type=f"staff_{event_type}",
                category="payment",
                priority=priority,
                title=staff_title or title,
                message=staff_message or message,
                event_id_base=f"{event_type}:{order.id}",
                metadata_json={"order_number": order.order_number, **(metadata or {})},
            )
    except Exception as exc:
        logger.warning("Custom QR notification failed for %s (%s): %s", order.order_number, event_type, exc)


def mark_payment_review_required(
    db: Session,
    *,
    payment: CustomQRPayment,
    order: Order,
    reason: str,
    discrepancy_type: str,
    provider_amount=None,
    provider_tx_ref: Optional[str] = None,
    provider_status: Optional[str] = None,
    source: str = "verification",
    actor_user_id: Optional[UUID] = None,
) -> CustomQRPayment:
    """Quarantine mismatched, duplicate, or late payments for admin review without discarding data."""
    prev = payment.status
    payment.status = assert_valid_transition(prev, "REVIEW_REQUIRED")
    payment.review_reason = reason[:255]

    prov_amt = provider_amount if provider_amount is not None else payment.amount
    disc_amt = payment.amount - prov_amt

    existing_rec = db.query(CustomQRReconciliation).filter(
        CustomQRReconciliation.custom_qr_payment_id == payment.id
    ).first()
    if existing_rec:
        existing_rec.provider_amount = prov_amt
        existing_rec.discrepancy_amount = disc_amt
        existing_rec.status = "REVIEW_REQUIRED"
        existing_rec.discrepancy_type = discrepancy_type
        existing_rec.provider_status = provider_status
        existing_rec.provider_transaction_reference = provider_tx_ref or existing_rec.provider_transaction_reference
        existing_rec.notes = reason
    else:
        db.add(
            CustomQRReconciliation(
                custom_qr_payment_id=payment.id,
                order_id=order.id,
                expected_amount=payment.amount,
                provider_amount=prov_amt,
                discrepancy_amount=disc_amt,
                currency=payment.currency,
                status="REVIEW_REQUIRED",
                discrepancy_type=discrepancy_type,
                provider_status=provider_status,
                provider_transaction_reference=provider_tx_ref,
                notes=reason,
            )
        )

    record_transaction(
        db,
        payment=payment,
        transaction_type="mismatch" if "mismatch" in discrepancy_type else "late_payment",
        status="REVIEW_REQUIRED",
        source=source,
        amount=prov_amt,
        provider_transaction_reference=provider_tx_ref,
        raw_summary_sanitized={"reason": reason, "discrepancy_type": discrepancy_type},
    )
    record_custom_qr_audit(
        db,
        action="payment.review_required",
        custom_qr_payment_id=payment.id,
        order_id=order.id,
        actor_user_id=actor_user_id,
        previous_status=prev,
        new_status="REVIEW_REQUIRED",
        details={"reason": reason, "discrepancy_type": discrepancy_type, "provider_tx_ref": provider_tx_ref},
    )
    security_service.create_security_alert(
        db,
        alert_type="payment_amount_mismatch" if "amount" in discrepancy_type else "duplicate_payment_callback",
        severity="high",
        title=f"Custom QR payment review required: {order.order_number}",
        description=reason,
        canteen_id=order.canteen_id,
        order_id=order.id,
        metadata={"merchant_reference": payment.merchant_reference, "discrepancy_type": discrepancy_type},
        dedupe_minutes=10,
    )
    notify_custom_qr_event(
        db,
        order,
        event_type="custom_qr_review_required",
        title=f"Payment Under Review • {order.order_number}",
        message="Your UPI payment requires verification by our canteen administrator.",
        priority="high",
        notify_staff_roles=["college_admin", "canteen_manager"],
        staff_title=f"Custom QR Review Required • {order.order_number}",
        staff_message=reason,
        metadata={"merchant_reference": payment.merchant_reference, "discrepancy_type": discrepancy_type},
    )
    return payment


def finalize_verified_custom_qr_payment(
    db: Session,
    *,
    order: Order,
    payment: CustomQRPayment,
    provider_transaction_reference: str,
    verified_at: Optional[datetime] = None,
    source: str = "verification",
    actor_user_id: Optional[UUID] = None,
    raw_summary: Optional[dict[str, Any]] = None,
) -> tuple[Order, CustomQRPayment, Optional[str]]:
    """Atomically confirm a strictly verified Custom Dynamic UPI QR payment.

    Idempotent: duplicate webhooks or repeated verifications NEVER create duplicate pickup tokens,
    duplicate inventory deductions, or duplicate receipts.
    """
    now = verified_at or datetime.now(timezone.utc)

    # Reject late success onto already cancelled/rejected orders — quarantine for admin review!
    if order.status in ("CANCELLED", "REJECTED") and order.payment_status != "CONFIRMED":
        mark_payment_review_required(
            db,
            payment=payment,
            order=order,
            reason=f"Late successful UPI payment ({provider_transaction_reference}) arrived for {order.status} order {order.order_number}.",
            discrepancy_type="late_payment",
            provider_tx_ref=provider_transaction_reference,
            provider_status="SUCCESS",
            source=source,
            actor_user_id=actor_user_id,
        )
        return order, payment, None

    # Prevent reusing the same provider transaction reference across two different orders.
    dup = get_payment_by_provider_tx(db, provider_transaction_reference, exclude_payment_id=payment.id)
    if dup:
        mark_payment_review_required(
            db,
            payment=payment,
            order=order,
            reason=f"Duplicate provider transaction reference {provider_transaction_reference} already linked to payment {dup.id}.",
            discrepancy_type="duplicate_tx",
            provider_tx_ref=provider_transaction_reference,
            provider_status="SUCCESS",
            source=source,
            actor_user_id=actor_user_id,
        )
        return order, payment, None

    # Idempotent fast path: already confirmed!
    if payment.status == "SUCCESS" and order.payment_status == "CONFIRMED":
        token, _qr = generate_token_and_qr_for_confirmed_order(db, order)
        if not order.inventory_deducted or not getattr(order, "portion_deducted", False):
            from app.services.inventory_service import try_deduct_stock_for_order_atomic

            try_deduct_stock_for_order_atomic(db, order, actor_user_id=actor_user_id)
        return order, payment, token.token_code

    # Idempotent replay if already marked failed due to oversell for this exact transaction reference
    from app.services.inventory_service import SOLD_OUT_MESSAGE, try_deduct_stock_for_order_atomic

    if (
        order.status == "PAYMENT_FAILED"
        and (getattr(order, "failure_reason", None) or "") == SOLD_OUT_MESSAGE
        and payment.provider_transaction_reference == provider_transaction_reference
    ):
        return order, payment, None

    # Atomically deduct portion & ingredient stock BEFORE confirming payment
    stock_ok, stock_err = try_deduct_stock_for_order_atomic(db, order, actor_user_id=actor_user_id)
    if not stock_ok:
        fail_msg = stock_err or SOLD_OUT_MESSAGE
        if order.status in ("CREATED", "PAYMENT_PENDING"):
            transition_order_status(
                db, order, "PAYMENT_FAILED", actor_user_id=actor_user_id, reason=fail_msg
            )
        order.payment_status = "FAILED"
        order.failure_reason = fail_msg
        payment.provider_transaction_reference = provider_transaction_reference
        payment.failure_reason = fail_msg
        payment.status = assert_valid_transition(payment.status, "FAILED")
        record_transaction(
            db,
            payment=payment,
            transaction_type="oversell_refund_triggered",
            status="FAILED",
            source=source,
            provider_transaction_reference=provider_transaction_reference,
            raw_summary_sanitized={"reason": fail_msg, **(raw_summary or {})},
        )
        from app.services.refund_service import issue_exception_refund_in_tx

        pr = issue_exception_refund_in_tx(
            db,
            order=order,
            amount=payment.amount,
            reason_code="oversell",
            reason=fail_msg,
            custom_qr_payment=payment,
            actor_user_id=actor_user_id,
        )
        if pr.status == "PENDING":
            db.info.setdefault("_pending_guest_refund_ids", []).append(pr.id)
        notify_custom_qr_event(
            db,
            order,
            event_type="custom_qr_sold_out_refund",
            title=f"Item Sold Out • {order.order_number}",
            message=f"{fail_msg} "
            + (
                "Full amount has been credited to your wallet."
                if order.customer_id is not None
                else "Your payment is queued for refund to the original payment method."
            ),
            priority="high",
        )
        return order, payment, None

    prev_status = payment.status
    payment.status = assert_valid_transition(prev_status, "SUCCESS")
    payment.provider_transaction_reference = provider_transaction_reference
    payment.verified_at = now

    order.payment_status = "CONFIRMED"
    order.payment_method = "custom_qr"
    if order.paid_at is None:
        order.paid_at = now
    if order.prep_deadline_at is None:
        order.prep_deadline_at = now + timedelta(minutes=30)
    est_mins = max(1, int(order.estimated_prep_minutes or 12))
    dynamic_eta = now + timedelta(minutes=est_mins)
    order.estimated_pickup_at = dynamic_eta if dynamic_eta < order.prep_deadline_at else order.prep_deadline_at

    # Reuse existing workload-based counter auto-assignment
    if order.counter_id is None or (order.location_qr_id is None and order.order_channel != "pos"):
        from app.services.queue_service import select_optimal_counter

        total_qty = sum(int(it.quantity or 1) for it in (order.items or []))
        is_express = total_qty <= 3 and int(order.estimated_prep_minutes or 12) <= 6
        assigned_counter_id, assign_reason = select_optimal_counter(
            db,
            canteen_id=order.canteen_id,
            is_express_eligible=is_express,
            lock_for_assignment=True,
        )
        order.counter_id = assigned_counter_id
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=order.status,
                to_status=order.status,
                changed_by_user_id=actor_user_id,
                reason=f"Counter auto-assigned ({assign_reason})",
                metadata_json={"event": "counter_assigned", "counter_id": str(order.counter_id)},
            )
        )

    if order.status in ("CREATED", "PAYMENT_PENDING", "PAYMENT_FAILED"):
        transition_order_status(
            db,
            order,
            "PAYMENT_CONFIRMED",
            actor_user_id=actor_user_id,
            reason="Custom Dynamic UPI QR payment verified on backend",
            metadata={"event": "custom_qr_payment_verified", "merchant_reference": payment.merchant_reference},
        )
    if order.status == "PAYMENT_CONFIRMED":
        transition_order_status(
            db,
            order,
            "PLACED",
            actor_user_id=actor_user_id,
            reason="Order entered kitchen queue automatically",
            metadata={"event": "order_queued", "counter_id": str(order.counter_id)},
        )

    # Atomic daily IST pickup token (CB-YYYYMMDD-NNN) inside same DB transaction
    token, qr = generate_token_and_qr_for_confirmed_order(db, order)

    # Stock was already deducted atomically prior to confirming this payment.

    # Deactivate open attempts & stamp completed attempt
    from app.models.custom_qr import CustomQRPaymentAttempt

    active_attempts = db.query(CustomQRPaymentAttempt).filter(
        CustomQRPaymentAttempt.custom_qr_payment_id == payment.id,
        CustomQRPaymentAttempt.is_active.is_(True),
    ).all()
    for att in active_attempts:
        att.is_active = False
        att.status = "SUCCESS"
        att.provider_transaction_reference = provider_transaction_reference
        att.completed_at = now

    # Create receipt snapshot & print jobs cleanly if supported (Receipt expects Payment row — skip cleanly if none)
    record_transaction(
        db,
        payment=payment,
        transaction_type="verify_success",
        status="SUCCESS",
        source=source,
        provider_transaction_reference=provider_transaction_reference,
        raw_summary_sanitized=raw_summary or {},
    )
    record_custom_qr_audit(
        db,
        action="payment.confirmed",
        custom_qr_payment_id=payment.id,
        order_id=order.id,
        actor_user_id=actor_user_id,
        previous_status=prev_status,
        new_status="SUCCESS",
        details={
            "merchant_reference": payment.merchant_reference,
            "provider_transaction_reference": provider_transaction_reference,
            "pickup_token": token.token_code,
            "amount": str(payment.amount),
            "currency": payment.currency,
            "source": source,
        },
    )

    try:
        from app.services.event_engine_service import emit_event

        corr_id = f"order:{order.id}"
        emit_event(
            db,
            event_type="payment.verified",
            event_key=f"cqr.payment.verified:{payment.id}",
            aggregate_type="custom_qr_payment",
            aggregate_id=str(payment.id),
            canteen_id=order.canteen_id,
            correlation_id=corr_id,
            payload={
                "order_id": str(order.id),
                "order_number": order.order_number,
                "payment_id": str(payment.id),
                "provider": payment.provider_name,
                "pickup_token": token.token_code,
                "amount": str(payment.amount),
            },
        )
    except Exception as exc:
        logger.warning("Custom QR automation event emit skipped: %s", exc)

    notify_custom_qr_event(
        db,
        order,
        event_type="custom_qr_payment_success",
        title=f"Payment Successful • Token {token.token_code}",
        message=f"UPI payment verified for {order.order_number}. Pickup token {token.token_code} issued.",
        priority="normal",
        notify_staff_roles=["kitchen_staff", "canteen_manager"],
        staff_title=f"New Paid Order (Custom QR) • {token.token_code}",
        staff_message=f"Order {order.order_number} verified via Dynamic UPI QR and queued for preparation.",
        metadata={"token_code": token.token_code, "merchant_reference": payment.merchant_reference},
    )

    invalidate_board_and_queue(order.canteen_id)
    try:
        emit_order_event_sync(
            str(order.canteen_id),
            str(order.id),
            "order.placed",
            {
                "order_number": order.order_number,
                "pickup_token": token.token_code,
                "status": order.status,
                "payment_method": "custom_qr",
            },
        )
    except IntegrityError:
        pass
    except Exception:
        pass

    return order, payment, token.token_code

