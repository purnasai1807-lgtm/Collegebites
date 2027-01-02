import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.cache import invalidate_board_and_queue
from app.core.redis_client import safe_redis
from app.core.security import sha256_hex
from app.core.time_utils import get_college_tz
from app.integrations.razorpay_client import razorpay_gateway
from app.models.college import Canteen
from app.models.menu import FoodCategory, FoodItem, Recipe, RecipeIngredient
from app.models.order import Order, OrderItem, OrderStatusHistory, PickupSlot, SlotReservation
from app.models.payment import (
    Payment,
    PaymentReconciliation,
    PaymentTransaction,
    PaymentWebhookEvent,
)
from app.schemas.order import OrderOut
from app.schemas.payment import (
    CounterPaymentCollectRequest,
    RazorpayFailureRequest,
    RazorpayVerifyRequest,
    ReconcileRequest,
)
from app.services import security_service
from app.services.audit_service import record_audit_log
from app.services.order_service import rollback_unpaid_incentives, serialize_order, transition_order_status
from app.services.receipt_service import (
    create_receipt_for_order,
    ensure_customer_receipt_print_job,
    ensure_kitchen_receipt_print_job,
)
from app.services.token_service import generate_token_and_qr_for_confirmed_order
from app.websockets import emit_order_event_sync


def _authorize_payment_actor(
    order: Order,
    *,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    staff_canteen_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
    provider_order_id: Optional[str] = None,
    expected_provider_order_id: Optional[str] = None,
) -> None:
    if is_staff:
        if staff_canteen_id and order.canteen_id != staff_canteen_id:
            raise HTTPException(status_code=403, detail="Staff user is not authorized for this canteen")
        return
    if order.customer_id and user_id == order.customer_id:
        return
    if order.is_guest and guest_access_token and order.guest_access_token_hash == sha256_hex(guest_access_token):
        return
    if provider_order_id and expected_provider_order_id and provider_order_id == expected_provider_order_id:
        return
    if not user_id and not guest_access_token and not provider_order_id:
        raise HTTPException(status_code=401, detail="Authentication or guest access token required")
    raise HTTPException(status_code=403, detail="Not authorized to update payment state for this order")


def _matches_order_razorpay_id(payment: Payment, razorpay_order_id: str) -> bool:
    clean_id = (razorpay_order_id or "").strip()
    if not clean_id:
        return False
    if payment.provider_order_id == clean_id:
        return True
    meta = payment.gateway_metadata if isinstance(payment.gateway_metadata, dict) else {}
    for prev in meta.get("previous_provider_orders") or []:
        if isinstance(prev, dict) and prev.get("provider") == "razorpay" and prev.get("provider_order_id") == clean_id:
            return True
    return False


def _finalize_confirmed_payment(
    db: Session,
    *,
    order: Order,
    payment: Payment,
    provider_payment_id: Optional[str],
    payment_method: Optional[str],
    payment_reference: str,
    actor_user_id: Optional[UUID],
    raw_summary: Optional[dict[str, Any]] = None,
    allow_recover_payment_failed: bool = False,
) -> OrderOut:
    """
    Shared atomic finalization when payment is verified by Razorpay HMAC signature,
    Razorpay webhook, Razorpay server reconciliation, or authorized cashier counter POS collection.
    Idempotent across retries and duplicate webhook deliveries.
    """
    now = datetime.now(timezone.utc)
    if order.status in ("CANCELLED", "REJECTED") or (
        order.status == "PAYMENT_FAILED"
        and (
            not allow_recover_payment_failed
            or (getattr(order, "failure_reason", None) or "") == "Sorry, this item just sold out."
        )
    ):
        # Idempotent replay guard: if this exact payment already triggered an oversell refund, return it without double-refunding
        if (
            order.status == "PAYMENT_FAILED"
            and (getattr(order, "failure_reason", None) or "") == "Sorry, this item just sold out."
            and (
                (provider_payment_id and payment.provider_payment_id == provider_payment_id)
                or payment.payment_reference == payment_reference
            )
        ):
            loaded = db.scalar(
                select(Order)
                .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
                .where(Order.id == order.id)
            )
            return serialize_order(db, loaded)
        db.add(
            PaymentTransaction(
                payment_id=payment.id,
                order_id=order.id,
                transaction_type="late_capture_conflict",
                amount=payment.amount,
                status="CONFLICT",
                external_reference=payment_reference,
                raw_summary={"order_status": order.status, **(raw_summary or {})},
            )
        )
        record_audit_log(
            db,
            action="payment.late_conflict_retained",
            entity_type="order",
            entity_id=order.order_number,
            actor_user_id=actor_user_id,
            details={"order_status": order.status, "payment_reference": payment_reference},
        )
        security_service.create_security_alert(
            db,
            alert_type="duplicate_payment_callback",
            severity="high",
            title=f"Late payment capture on terminal order {order.order_number}",
            description=f"Captured payment callback ({payment_reference}) arrived for {order.status} order {order.order_number}. Logged for finance conflict review.",
            canteen_id=order.canteen_id,
            order_id=order.id,
            metadata={"order_status": order.status, "payment_reference": payment_reference},
            dedupe_minutes=15,
        )
        try:
            from app.services.notification_service import notify_duplicate_payment_investigation

            notify_duplicate_payment_investigation(db, order, payment_reference)
        except Exception:
            pass
        db.commit()
        raise HTTPException(
            status_code=409,
            detail=f"Order {order.order_number} is already {order.status}; token cannot be issued.",
        )

    if provider_payment_id:
        dup_pay = db.scalar(
            select(Payment).where(
                Payment.provider_payment_id == provider_payment_id,
                Payment.id != payment.id,
            )
        )
        if dup_pay:
            security_service.create_security_alert(
                db,
                alert_type="duplicate_payment_callback",
                severity="high",
                title=f"Duplicate payment reference {provider_payment_id} blocked",
                description=f"Payment reference {provider_payment_id} was submitted for order {order.order_number} but belongs to payment {dup_pay.id}.",
                canteen_id=order.canteen_id,
                order_id=order.id,
                metadata={"existing_payment_id": str(dup_pay.id), "provider_payment_id": provider_payment_id},
            )
            try:
                from app.services.notification_service import notify_duplicate_payment_investigation

                notify_duplicate_payment_investigation(db, order, provider_payment_id)
            except Exception:
                pass
            db.commit()
            raise HTTPException(status_code=409, detail="Payment reference already used for another order")

    if payment.status == "CONFIRMED" and order.payment_status == "CONFIRMED":
        token, qr = generate_token_and_qr_for_confirmed_order(db, order)
        receipt = create_receipt_for_order(db, order, token, qr, payment)
        ensure_customer_receipt_print_job(db, order, receipt, payment=payment, actor_user_id=actor_user_id)
        ensure_kitchen_receipt_print_job(db, order, receipt, payment=payment, actor_user_id=actor_user_id)
        if not order.inventory_deducted or not getattr(order, "portion_deducted", False):
            from app.services.inventory_service import try_deduct_stock_for_order_atomic

            try_deduct_stock_for_order_atomic(db, order, actor_user_id=actor_user_id)
        try:
            from app.services.invoice_service import ensure_invoice_for_order

            ensure_invoice_for_order(db, order, payment=payment)
        except ImportError:
            pass
        db.commit()
        db.expire_all()
        loaded = db.scalar(
            select(Order)
            .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
            .where(Order.id == order.id)
        )
        return serialize_order(db, loaded)

    # Check for active/expired StockReservation (atomic portion reservation lifecycle)
    from app.models.stock_reservation import StockReservation
    from app.services.stock_reservation_service import (
        confirm_reservation_on_payment,
        initiate_automatic_refund,
    )

    if order.status == "PAYMENT_EXCEPTION" or order.payment_status in (
        "REFUND_PENDING",
        "REFUND_PROCESSING",
        "REFUNDED",
    ):
        loaded_exc = db.scalar(
            select(Order)
            .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
            .where(Order.id == order.id)
        )
        return serialize_order(db, loaded_exc or order)

    has_stock_res = db.scalar(select(StockReservation.id).where(StockReservation.order_id == order.id)) is not None
    if has_stock_res:
        fulfilled, fulfill_reason, stock_res = confirm_reservation_on_payment(
            db,
            order=order,
            payment_id=payment.id,
            provider_payment_id=provider_payment_id or payment_reference,
            source=(raw_summary or {}).get("webhook_event") or "payment_verify",
        )
        if not fulfilled:
            if payment.provider == "counter_pos":
                db.add(
                    PaymentTransaction(
                        payment_id=payment.id,
                        order_id=order.id,
                        transaction_type="pos_sold_out_conflict",
                        amount=payment.amount,
                        status="CONFLICT",
                        external_reference=payment_reference,
                        raw_summary={"reason": fulfill_reason, **(raw_summary or {})},
                    )
                )
                db.commit()
                raise HTTPException(
                    status_code=409,
                    detail="Sorry, this item just sold out. Please return or reverse the payment.",
                )
            initiate_automatic_refund(
                db,
                order=order,
                payment=payment,
                reservation=stock_res,
                provider_payment_id=provider_payment_id or payment_reference,
                reason=f"Item unavailable at payment confirmation ({fulfill_reason})",
                source=(raw_summary or {}).get("webhook_event") or "payment_verify",
                actor_user_id=actor_user_id,
            )
            db.commit()
            db.expire_all()
            loaded_ref = db.scalar(
                select(Order)
                .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
                .where(Order.id == order.id)
            )
            return serialize_order(db, loaded_ref or order)
        # Mark portions already atomically consumed so origin/main's helper doesn't double-deduct.
        order.portion_deducted = True
    else:
        # Legacy / wallet / counter POS path: preserve origin/main's atomic portion+ingredient deduction
        from app.services.inventory_service import SOLD_OUT_MESSAGE, try_deduct_stock_for_order_atomic

        stock_ok, stock_err = try_deduct_stock_for_order_atomic(db, order, actor_user_id=actor_user_id)
        if not stock_ok:
            fail_msg = stock_err or SOLD_OUT_MESSAGE
            if order.status in ("CREATED", "PAYMENT_PENDING"):
                transition_order_status(
                    db, order, "PAYMENT_FAILED", actor_user_id=actor_user_id, reason=fail_msg
                )
            order.payment_status = "FAILED"
            order.failure_reason = fail_msg
            payment.status = "FAILED"
            payment.failure_reason = fail_msg
            if provider_payment_id:
                payment.provider_payment_id = provider_payment_id
            if payment_method:
                payment.method = payment_method
            payment.payment_reference = payment_reference
            payment.recorded_by_user_id = actor_user_id

            resv = db.scalar(select(SlotReservation).where(SlotReservation.order_id == order.id))
            if resv and resv.status == "reserved":
                resv.status = "released"
                slot = db.scalar(select(PickupSlot).where(PickupSlot.id == resv.pickup_slot_id).with_for_update())
                if slot and slot.reserved_count > 0:
                    slot.reserved_count -= 1
                    safe_redis(lambda r: r.decr(f"cb:slot:{slot.id}:reserved"))

            if payment.provider == "counter_pos":
                db.add(
                    PaymentTransaction(
                        payment_id=payment.id,
                        order_id=order.id,
                        transaction_type="pos_sold_out_conflict",
                        amount=payment.amount,
                        status="CONFLICT",
                        external_reference=payment_reference,
                        raw_summary={"reason": fail_msg, **(raw_summary or {})},
                    )
                )
                record_audit_log(
                    db,
                    action="payment.pos_sold_out",
                    entity_type="order",
                    entity_id=order.order_number,
                    actor_user_id=actor_user_id,
                    details={"reason": fail_msg, "payment_method": payment.method},
                )
                db.commit()
                raise HTTPException(
                    status_code=409,
                    detail="Sorry, this item just sold out. Please return or reverse the payment.",
                )

            from app.services.refund_service import dispatch_guest_pending_refund, issue_exception_refund_in_tx

            db.add(
                PaymentTransaction(
                    payment_id=payment.id,
                    order_id=order.id,
                    transaction_type="oversell_refund_triggered",
                    amount=payment.amount,
                    status="FAILED",
                    external_reference=payment_reference,
                    raw_summary={"reason": fail_msg, **(raw_summary or {})},
                )
            )
            pr = issue_exception_refund_in_tx(
                db,
                order=order,
                amount=payment.amount,
                reason_code="oversell",
                reason=fail_msg,
                payment=payment,
                actor_user_id=actor_user_id,
            )
            order_id_val = order.id
            canteen_id_val = order.canteen_id
            order_number_val = order.order_number
            pending_guest_rf_id = pr.id if pr.status == "PENDING" else None
            db.commit()
            if pending_guest_rf_id is not None:
                dispatch_guest_pending_refund(db, pending_guest_rf_id)
            emit_order_event_sync(
                str(canteen_id_val),
                str(order_id_val),
                "order.failed",
                {"order_number": order_number_val, "status": "PAYMENT_FAILED", "failure_reason": fail_msg},
            )
            db.expire_all()
            loaded = db.scalar(
                select(Order)
                .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
                .where(Order.id == order_id_val)
            )
            return serialize_order(db, loaded)

    payment.status = "CONFIRMED"
    if provider_payment_id:
        payment.provider_payment_id = provider_payment_id
    if payment_method:
        payment.method = payment_method
    payment.payment_reference = payment_reference
    payment.confirmed_at = now
    payment.recorded_by_user_id = actor_user_id

    db.add(
        PaymentTransaction(
            payment_id=payment.id,
            order_id=order.id,
            transaction_type="capture" if payment.provider == "razorpay" else "pos_collect",
            amount=payment.amount,
            status="CONFIRMED",
            external_reference=payment_reference,
            raw_summary=raw_summary or {},
        )
    )

    order.payment_status = "CONFIRMED"
    order.payment_method = payment.method or order.payment_method
    if order.paid_at is None:
        order.paid_at = now
    if order.prep_deadline_at is None:
        order.prep_deadline_at = now + timedelta(minutes=30)
    est_mins = max(1, int(order.estimated_prep_minutes or 12))
    dynamic_eta = now + timedelta(minutes=est_mins)
    order.estimated_pickup_at = dynamic_eta if dynamic_eta < order.prep_deadline_at else order.prep_deadline_at

    # Concurrency-safe workload-based counter auto-assignment upon verified payment
    # (Preserves explicit counter pins from location QR scans or direct POS counter selection.)
    if order.counter_id is None or (order.location_qr_id is None and order.order_channel != "pos"):
        from app.services.queue_service import select_optimal_counter

        total_qty = sum(int(it.quantity or 1) for it in (order.items or []))
        is_express_eligible = total_qty <= 3 and int(order.estimated_prep_minutes or 12) <= 6
        assigned_counter_id, assign_reason = select_optimal_counter(
            db,
            canteen_id=order.canteen_id,
            is_express_eligible=is_express_eligible,
            lock_for_assignment=True,
        )
        order.counter_id = assigned_counter_id
        from app.models.order import OrderStatusHistory

        db.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=order.status,
                to_status=order.status,
                changed_by_user_id=actor_user_id,
                reason=f"Counter auto-assigned ({assign_reason})",
                metadata_json={"event": "counter_assigned", "counter_id": str(order.counter_id), "reason": assign_reason},
            )
        )

    if order.status in ("CREATED", "PAYMENT_PENDING", "PAYMENT_FAILED"):
        reason_msg = (
            "Payment recovered via Razorpay gateway verification after timeout"
            if order.status == "PAYMENT_FAILED"
            else "Payment verified on backend"
        )
        transition_order_status(
            db,
            order,
            "PAYMENT_CONFIRMED",
            actor_user_id=actor_user_id,
            reason=reason_msg,
            metadata={"event": "payment_verified", "prep_deadline_at": order.prep_deadline_at.isoformat()},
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

    order_id_val = order.id
    canteen_id_val = order.canteen_id
    order_number_val = order.order_number
    try:
        token, qr = generate_token_and_qr_for_confirmed_order(db, order)
        receipt = create_receipt_for_order(db, order, token, qr, payment)
        ensure_customer_receipt_print_job(db, order, receipt, payment=payment, actor_user_id=actor_user_id)
        kitchen_print_job = ensure_kitchen_receipt_print_job(
            db, order, receipt, payment=payment, actor_user_id=actor_user_id
        )
        try:
            from app.services.invoice_service import ensure_invoice_for_order

            ensure_invoice_for_order(db, order, payment=payment)
        except ImportError:
            pass

        # Stock was already deducted atomically inside this transaction prior to confirming payment.
        record_audit_log(
            db,
            action="payment.confirmed",
            entity_type="order",
            entity_id=order.order_number,
            actor_user_id=actor_user_id,
            details={
                "payment_id": str(payment.id),
                "payment_reference": payment_reference,
                "pickup_token": token.token_code,
                "amount": str(payment.amount),
            },
        )
        token_code_val = token.token_code

        # Transactional central automation outbox chain (committed atomically with payment & order)
        from app.services.event_engine_service import emit_event

        corr_id = f"order:{order.id}"
        ev_pay, _ = emit_event(
            db,
            event_type="payment.verified",
            event_key=f"payment.verified:{payment.id}",
            aggregate_type="payment",
            aggregate_id=str(payment.id),
            canteen_id=order.canteen_id,
            correlation_id=corr_id,
            payload={
                "order_id": str(order.id),
                "order_number": order.order_number,
                "payment_id": str(payment.id),
                "amount": str(payment.amount),
                "method": payment.method,
            },
        )
        ev_act, _ = emit_event(
            db,
            event_type="order.activated",
            event_key=f"order.activated:{order.id}",
            aggregate_type="order",
            aggregate_id=str(order.id),
            canteen_id=order.canteen_id,
            correlation_id=corr_id,
            causation_event_id=ev_pay.id,
            payload={
                "order_id": str(order.id),
                "order_number": order.order_number,
                "pickup_token": token_code_val,
                "status": order.status,
            },
        )
        emit_event(
            db,
            event_type="token.generated",
            event_key=f"token.generated:{order.id}",
            aggregate_type="order",
            aggregate_id=str(order.id),
            canteen_id=order.canteen_id,
            correlation_id=corr_id,
            causation_event_id=ev_act.id,
            payload={
                "order_id": str(order.id),
                "order_number": order.order_number,
                "pickup_token": token_code_val,
                "counter_id": str(order.counter_id) if order.counter_id else None,
            },
        )
        if order.counter_id is not None:
            emit_event(
                db,
                event_type="counter.assigned",
                event_key=f"counter.assigned:{order.id}:{order.counter_id}",
                aggregate_type="order",
                aggregate_id=str(order.id),
                canteen_id=order.canteen_id,
                correlation_id=corr_id,
                causation_event_id=ev_act.id,
                payload={
                    "order_id": str(order.id),
                    "order_number": order.order_number,
                    "counter_id": str(order.counter_id),
                },
            )
        emit_event(
            db,
            event_type="kitchen.dispatched",
            event_key=f"kitchen.dispatched:{order.id}",
            aggregate_type="order",
            aggregate_id=str(order.id),
            canteen_id=order.canteen_id,
            correlation_id=corr_id,
            causation_event_id=ev_act.id,
            payload={
                "order_id": str(order.id),
                "order_number": order.order_number,
                "pickup_token": token_code_val,
                "kitchen_print_job_id": str(kitchen_print_job.id) if kitchen_print_job else None,
            },
        )
        emit_event(
            db,
            event_type="inventory.consumed",
            event_key=f"inventory.consumed:{order.id}",
            aggregate_type="order",
            aggregate_id=str(order.id),
            canteen_id=order.canteen_id,
            correlation_id=corr_id,
            causation_event_id=ev_act.id,
            payload={"order_id": str(order.id), "order_number": order.order_number},
        )
        emit_event(
            db,
            event_type="analytics.updated",
            event_key=f"analytics.updated:order_paid:{order.id}",
            aggregate_type="order",
            aggregate_id=str(order.id),
            canteen_id=order.canteen_id,
            correlation_id=corr_id,
            causation_event_id=ev_pay.id,
            payload={"order_id": str(order.id), "reason": "payment_verified"},
        )
        db.commit()
        invalidate_board_and_queue(canteen_id_val)
    except IntegrityError:
        db.rollback()
        already_loaded = db.scalar(
            select(Order)
            .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
            .where(Order.id == order_id_val)
        )
        if already_loaded is not None and already_loaded.payment_status == "CONFIRMED":
            return serialize_order(db, already_loaded)
        raise
    db.expire_all()

    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id_val)
    )

    if loaded is not None:
        try:
            from app.services.notification_service import notify_order_confirmed
            from app.services.queue_service import record_queue_estimate_for_order

            notify_order_confirmed(db, loaded, token_code_val)
            record_queue_estimate_for_order(db, loaded)
            db.commit()
        except Exception as exc:
            import logging

            logging.getLogger(__name__).warning("Post-confirmation notification/queue hook failed for %s: %s", order_number_val, exc)
            db.rollback()

    emit_order_event_sync(
        str(canteen_id_val),
        str(order_id_val),
        "order.placed",
        {
            "order_number": order_number_val,
            "pickup_token": token_code_val,
            "status": "PLACED",
            "kitchen_print_job_id": str(kitchen_print_job.id) if kitchen_print_job else None,
            "kitchen_print_status": kitchen_print_job.status if kitchen_print_job else None,
        },
    )

    return serialize_order(db, loaded)


def _record_invalid_webhook_and_alert(
    db: Session,
    *,
    provider: str,
    raw_body: bytes,
    reason: str,
) -> None:
    parsed_snippet: dict[str, Any] = {}
    try:
        raw_obj = json.loads(raw_body.decode("utf-8", errors="ignore"))
        if isinstance(raw_obj, dict):
            parsed_snippet = {
                "event": raw_obj.get("event") or raw_obj.get("type"),
                "event_id": raw_obj.get("event_id") or raw_obj.get("id"),
            }
    except Exception:
        parsed_snippet = {"raw_preview": raw_body[:300].decode("utf-8", errors="ignore")}

    evt_id = f"invalid_{provider}_{uuid4().hex[:12]}"
    db.add(
        PaymentWebhookEvent(
            provider=provider,
            event_id=evt_id,
            event_type=str(parsed_snippet.get("event") or "invalid_signature")[:120],
            signature_verified=False,
            processed=False,
            processing_error=reason[:500],
            payload=parsed_snippet,
        )
    )
    security_service.create_security_alert(
        db,
        alert_type="webhook_signature_invalid",
        severity="high",
        title=f"Invalid {provider.title()} webhook signature rejected",
        description=f"Webhook callback failed cryptographic verification: {reason}",
        metadata={"provider": provider, **parsed_snippet},
        dedupe_minutes=10,
    )
    try:
        from app.services.command_center_service import record_auto_incident

        record_auto_incident(
            db,
            canteen_id=None,
            category="security_alert",
            severity="high",
            title=f"Invalid {provider.title()} webhook signature rejected",
            description=f"Webhook callback failed cryptographic verification: {reason}",
            evidence={"provider": provider, **parsed_snippet},
            related_entity_type="webhook",
            related_entity_id=f"{provider}_invalid_sig",
        )
    except Exception:
        pass
    db.commit()


def _resolve_payment_by_provider_order(
    db: Session, *, provider_order_id: str, provider: Optional[str] = None
) -> Optional[Payment]:
    stmt = select(Payment).where(Payment.provider_order_id == provider_order_id)
    if provider:
        stmt = stmt.where(Payment.provider == provider)
    row = db.scalar(stmt)
    if row:
        return row
    tx = db.scalar(
        select(PaymentTransaction)
        .where(PaymentTransaction.external_reference == provider_order_id)
        .order_by(PaymentTransaction.created_at.desc())
    )
    return db.get(Payment, tx.payment_id) if tx else None


def _validate_gateway_amount_currency(
    db: Session,
    *,
    order: Order,
    payment: Payment,
    amount_paise: Optional[Any],
    currency: Optional[str],
    source: str,
    gateway_ref: Optional[str],
) -> bool:
    expected_paise = int((payment.amount * 100).quantize(Decimal("1")))
    expected_currency = (payment.currency or "INR").upper()
    mismatch_type: Optional[str] = None
    settled_dec = payment.amount
    detail_msg = ""

    if amount_paise is not None:
        try:
            actual_paise = int(amount_paise)
            settled_dec = (Decimal(actual_paise) / Decimal("100")).quantize(Decimal("0.01"))
            if actual_paise != expected_paise:
                mismatch_type = "amount_mismatch"
                detail_msg = f"Gateway amount ₹{settled_dec} does not match expected order total ₹{payment.amount}"
        except (TypeError, ValueError):
            mismatch_type = "amount_mismatch"
            detail_msg = f"Invalid gateway amount payload: {amount_paise!r}"

    if currency and str(currency).upper() != expected_currency:
        mismatch_type = mismatch_type or "currency_mismatch"
        detail_msg = f"Gateway currency {currency} does not match expected {expected_currency}"

    if not mismatch_type:
        return True

    discrepancy = (payment.amount - settled_dec).quantize(Decimal("0.01"))
    db.add(
        PaymentTransaction(
            payment_id=payment.id,
            order_id=order.id,
            transaction_type="amount_mismatch",
            amount=settled_dec,
            status="DISCREPANCY",
            external_reference=gateway_ref,
            raw_summary={"source": source, "reason": detail_msg, "currency": currency},
        )
    )
    existing_rec = db.scalar(select(PaymentReconciliation).where(PaymentReconciliation.payment_id == payment.id))
    if existing_rec:
        existing_rec.settled_amount = settled_dec
        existing_rec.discrepancy_amount = discrepancy
        existing_rec.status = "discrepancy"
        existing_rec.discrepancy_type = mismatch_type
        existing_rec.reconciliation_source = source
        existing_rec.gateway_provider = payment.provider
        existing_rec.gateway_reference = gateway_ref
        existing_rec.notes = detail_msg
    else:
        db.add(
            PaymentReconciliation(
                payment_id=payment.id,
                order_id=order.id,
                gateway_provider=payment.provider,
                gateway_reference=gateway_ref,
                expected_amount=payment.amount,
                settled_amount=settled_dec,
                discrepancy_amount=discrepancy,
                status="discrepancy",
                reconciliation_source=source,
                discrepancy_type=mismatch_type,
                notes=detail_msg,
            )
        )
    security_service.create_security_alert(
        db,
        alert_type="payment_amount_mismatch",
        severity="high",
        title=f"Payment discrepancy on {order.order_number}",
        description=detail_msg,
        canteen_id=order.canteen_id,
        order_id=order.id,
        metadata={"expected": str(payment.amount), "received": str(settled_dec), "source": source},
    )
    try:
        from app.services.command_center_service import record_auto_incident

        record_auto_incident(
            db,
            canteen_id=order.canteen_id,
            category="settlement_mismatch",
            severity="high",
            title=f"Payment verification mismatch on {order.order_number}",
            description=detail_msg,
            evidence={"expected": str(payment.amount), "received": str(settled_dec), "source": source},
            related_entity_type="order",
            related_entity_id=order.order_number,
        )
    except Exception:
        pass
    db.commit()
    return False


def verify_razorpay_checkout_payment(
    db: Session,
    payload: RazorpayVerifyRequest,
    actor_user_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
) -> OrderOut:
    order = db.scalar(select(Order).where(Order.id == payload.order_id).with_for_update())
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    payment = db.scalar(
        select(Payment).where(Payment.order_id == order.id, Payment.provider == "razorpay").with_for_update()
    )
    if not payment or not _matches_order_razorpay_id(payment, payload.razorpay_order_id):
        raise HTTPException(status_code=400, detail="Razorpay order reference does not match this order")

    _authorize_payment_actor(
        order,
        user_id=actor_user_id,
        guest_access_token=guest_access_token,
        provider_order_id=payload.razorpay_order_id,
        expected_provider_order_id=payload.razorpay_order_id,
    )

    if not razorpay_gateway.verify_payment_signature(
        razorpay_order_id=payload.razorpay_order_id,
        razorpay_payment_id=payload.razorpay_payment_id,
        razorpay_signature=payload.razorpay_signature,
    ):
        db.add(
            PaymentTransaction(
                payment_id=payment.id,
                order_id=order.id,
                transaction_type="authorize",
                amount=payment.amount,
                status="FAILED",
                external_reference=payload.razorpay_payment_id,
                raw_summary={"error": "signature_verification_failed"},
            )
        )
        db.commit()
        raise HTTPException(status_code=400, detail="Invalid Razorpay payment signature")

    verified_method = payload.payment_method or "upi"
    if razorpay_gateway.use_live_api:
        gw_pay = razorpay_gateway.fetch_payment(payload.razorpay_payment_id)
        if not gw_pay:
            raise HTTPException(
                status_code=502,
                detail="Unable to verify payment status with Razorpay gateway. Please retry or wait for webhook sync.",
            )
        if gw_pay.get("order_id") and gw_pay.get("order_id") != payload.razorpay_order_id:
            raise HTTPException(status_code=400, detail="Razorpay payment does not belong to this Razorpay order")
        gw_notes = gw_pay.get("notes") if isinstance(gw_pay.get("notes"), dict) else {}
        note_ord_num = str(gw_notes.get("order_number") or "").strip()
        if note_ord_num and note_ord_num != order.order_number:
            raise HTTPException(status_code=400, detail="Razorpay payment order reference does not match this order")

        expected_paise = int((payment.amount * 100).quantize(Decimal("1")))
        gw_status = str(gw_pay.get("status") or "").lower()
        if gw_status == "authorized":
            captured = razorpay_gateway.capture_payment(
                payload.razorpay_payment_id,
                expected_paise,
                currency=payment.currency or "INR",
            )
            if captured:
                gw_pay = captured
                gw_status = str(gw_pay.get("status") or "").lower()

        if gw_status == "failed":
            err_desc = str(gw_pay.get("error_description") or "Payment failed at Razorpay")[:255]
            if payment.status == "PENDING" and order.status == "PAYMENT_PENDING":
                mark_payment_failed(db, order=order, payment=payment, reason=err_desc)
            raise HTTPException(status_code=400, detail=err_desc)

        if gw_status != "captured":
            raise HTTPException(
                status_code=409,
                detail=f"Razorpay payment status is '{gw_status or 'pending'}', not captured yet.",
            )

        ok_amt = _validate_gateway_amount_currency(
            db,
            order=order,
            payment=payment,
            amount_paise=gw_pay.get("amount"),
            currency=gw_pay.get("currency"),
            source="gateway_verify",
            gateway_ref=payload.razorpay_payment_id,
        )
        if not ok_amt:
            raise HTTPException(status_code=400, detail="Gateway payment amount or currency does not match order total")
        verified_method = str(gw_pay.get("method") or verified_method)

    return _finalize_confirmed_payment(
        db,
        order=order,
        payment=payment,
        provider_payment_id=payload.razorpay_payment_id,
        payment_method=verified_method,
        payment_reference=payload.razorpay_payment_id,
        actor_user_id=actor_user_id or order.customer_id,
        raw_summary={"method": verified_method, "razorpay_order_id": payload.razorpay_order_id},
        allow_recover_payment_failed=True,
    )


def sync_razorpay_order_payment(
    db: Session,
    order_id: UUID,
    *,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    staff_canteen_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
) -> OrderOut:
    """
    Server-to-Razorpay reconciliation endpoint for cases where the customer completed
    payment in Razorpay Checkout (e.g., mobile UPI app switch) and the browser lost the callback.
    """
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    _authorize_payment_actor(
        order,
        user_id=user_id,
        is_staff=is_staff,
        staff_canteen_id=staff_canteen_id,
        guest_access_token=guest_access_token,
    )

    if order.payment_status == "CONFIRMED":
        return serialize_order(db, order)

    payment = db.scalar(
        select(Payment).where(Payment.order_id == order.id, Payment.provider == "razorpay").with_for_update()
    )
    if not payment or not payment.provider_order_id:
        return serialize_order(db, order)

    if not razorpay_gateway.use_live_api:
        return serialize_order(db, order)

    candidate_order_ids = [payment.provider_order_id]
    meta = payment.gateway_metadata if isinstance(payment.gateway_metadata, dict) else {}
    for prev in meta.get("previous_provider_orders") or []:
        if isinstance(prev, dict) and prev.get("provider_order_id"):
            candidate_order_ids.append(str(prev["provider_order_id"]))

    expected_paise = int((payment.amount * 100).quantize(Decimal("1")))
    for rzp_oid in candidate_order_ids:
        for item in razorpay_gateway.fetch_order_payments(rzp_oid):
            st = str(item.get("status") or "").lower()
            pid = str(item.get("id") or "")
            if not pid:
                continue
            if st == "authorized":
                cap = razorpay_gateway.capture_payment(pid, expected_paise, currency=payment.currency or "INR")
                if cap:
                    item = cap
                    st = str(item.get("status") or "").lower()
            if st == "captured":
                ok_amt = _validate_gateway_amount_currency(
                    db,
                    order=order,
                    payment=payment,
                    amount_paise=item.get("amount"),
                    currency=item.get("currency"),
                    source="gateway_sync",
                    gateway_ref=pid,
                )
                if not ok_amt:
                    raise HTTPException(status_code=400, detail="Captured Razorpay payment amount/currency mismatch")
                return _finalize_confirmed_payment(
                    db,
                    order=order,
                    payment=payment,
                    provider_payment_id=pid,
                    payment_method=str(item.get("method") or "razorpay"),
                    payment_reference=pid,
                    actor_user_id=user_id or order.customer_id,
                    raw_summary={"synced_from_razorpay": True, "razorpay_order_id": rzp_oid},
                    allow_recover_payment_failed=True,
                )

    return serialize_order(db, order)


def handle_razorpay_webhook(db: Session, raw_body: bytes, x_razorpay_signature: Optional[str]) -> dict[str, Any]:
    if not x_razorpay_signature or not razorpay_gateway.verify_webhook_signature(
        raw_body=raw_body, x_razorpay_signature=x_razorpay_signature
    ):
        _record_invalid_webhook_and_alert(
            db,
            provider="razorpay",
            raw_body=raw_body,
            reason="Missing or invalid X-Razorpay-Signature header",
        )
        raise HTTPException(status_code=400, detail="Invalid Razorpay webhook signature")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        _record_invalid_webhook_and_alert(
            db,
            provider="razorpay",
            raw_body=raw_body,
            reason="Malformed Razorpay webhook JSON payload",
        )
        raise HTTPException(status_code=400, detail="Malformed Razorpay webhook JSON payload") from exc

    event_type = payload.get("event", "unknown")
    payload_root = payload.get("payload", {}) if isinstance(payload.get("payload"), dict) else {}
    payment_entity = (payload_root.get("payment") or {}).get("entity") or {}
    order_entity = (payload_root.get("order") or {}).get("entity") or {}
    rzp_order_id = payment_entity.get("order_id") or order_entity.get("id")
    rzp_payment_id = payment_entity.get("id")
    event_id = payload.get("event_id") or f"{event_type}:{rzp_payment_id or rzp_order_id or 'none'}"

    existing_evt = db.scalar(
        select(PaymentWebhookEvent).where(
            PaymentWebhookEvent.provider == "razorpay", PaymentWebhookEvent.event_id == event_id
        )
    )
    if existing_evt and existing_evt.processed:
        return {"status": "already_processed", "event_id": event_id}

    evt = existing_evt or PaymentWebhookEvent(
        provider="razorpay",
        event_id=event_id,
        event_type=event_type,
        signature_verified=True,
        processed=False,
        payload=payload,
    )
    if not existing_evt:
        try:
            with db.begin_nested():
                db.add(evt)
                db.flush()
        except IntegrityError:
            return {"status": "already_processed", "event_id": event_id}

    if event_type in ("payment.captured", "order.paid") and rzp_order_id:
        # Check if this Razorpay order is a spend-only Wallet top-up
        from app.models.wallet import WalletTopup
        from app.services.wallet_service import confirm_razorpay_topup_in_tx

        topup_ro = db.scalar(select(WalletTopup).where(WalletTopup.razorpay_order_id == rzp_order_id))
        if topup_ro is not None:
            topup = db.scalar(select(WalletTopup).where(WalletTopup.id == topup_ro.id).with_for_update())
            amt_paise = (
                payment_entity.get("amount")
                if payment_entity.get("amount") is not None
                else order_entity.get("amount_paid")
            )
            curr_val = payment_entity.get("currency") or order_entity.get("currency")
            expected_paise = int((topup.amount * 100).quantize(Decimal("1")))
            if (amt_paise is not None and int(amt_paise) != expected_paise) or (
                curr_val and str(curr_val).upper() != topup.currency.upper()
            ):
                evt.processed = True
                evt.processing_error = "wallet_topup_amount_or_currency_mismatch"
                evt.processed_at = datetime.now(timezone.utc)
                db.commit()
                return {"status": "discrepancy_flagged", "event_id": event_id}

            evt.processed = True
            evt.processed_at = datetime.now(timezone.utc)
            confirm_razorpay_topup_in_tx(
                db,
                topup=topup,
                razorpay_payment_id=rzp_payment_id or rzp_order_id,
                actor_user_id=topup.user_id,
                source="webhook",
            )
            db.commit()
            return {"status": "processed", "event_id": event_id, "purpose": "wallet_topup"}

        pay_row_ro = _resolve_payment_by_provider_order(db, provider_order_id=rzp_order_id, provider="razorpay")
        if pay_row_ro:
            order = db.scalar(select(Order).where(Order.id == pay_row_ro.order_id).with_for_update())
            payment = db.scalar(select(Payment).where(Payment.id == pay_row_ro.id).with_for_update())
            if order and payment:
                amt_paise = (
                    payment_entity.get("amount")
                    if payment_entity.get("amount") is not None
                    else order_entity.get("amount_paid")
                )
                curr_val = payment_entity.get("currency") or order_entity.get("currency")
                ok_amt = _validate_gateway_amount_currency(
                    db,
                    order=order,
                    payment=payment,
                    amount_paise=amt_paise,
                    currency=curr_val,
                    source="webhook",
                    gateway_ref=rzp_payment_id or rzp_order_id,
                )
                if not ok_amt:
                    evt.processed = True
                    evt.processing_error = "amount_or_currency_mismatch"
                    evt.processed_at = datetime.now(timezone.utc)
                    db.commit()
                    return {"status": "discrepancy_flagged", "event_id": event_id}

                evt.processed = True
                evt.processed_at = datetime.now(timezone.utc)
                wh_notes = payment_entity.get("notes") if isinstance(payment_entity.get("notes"), dict) else {}
                note_ord_num = str(wh_notes.get("order_number") or "").strip()
                if note_ord_num and note_ord_num != order.order_number:
                    evt.processing_error = "order_number_mismatch"
                    db.commit()
                    return {"status": "discrepancy_flagged", "event_id": event_id}
                if order.status in ("CANCELLED", "REJECTED"):
                    try:
                        _finalize_confirmed_payment(
                            db,
                            order=order,
                            payment=payment,
                            provider_payment_id=rzp_payment_id,
                            payment_method=payment_entity.get("method", "razorpay"),
                            payment_reference=rzp_payment_id or rzp_order_id,
                            actor_user_id=order.customer_id,
                            raw_summary={"webhook_event": event_type, "method": payment_entity.get("method")},
                        )
                    except HTTPException:
                        pass
                    return {"status": "late_capture_conflict_logged", "event_id": event_id}
                out_res = _finalize_confirmed_payment(
                    db,
                    order=order,
                    payment=payment,
                    provider_payment_id=rzp_payment_id,
                    payment_method=payment_entity.get("method", "razorpay"),
                    payment_reference=rzp_payment_id or rzp_order_id,
                    actor_user_id=order.customer_id,
                    raw_summary={"webhook_event": event_type, "method": payment_entity.get("method")},
                    allow_recover_payment_failed=True,
                )
                if out_res.status == "PAYMENT_FAILED" and out_res.failure_reason == "Sorry, this item just sold out.":
                    return {
                        "status": (
                            "sold_out_refunded"
                            if out_res.refund_status == "COMPLETED"
                            else "sold_out_flagged_for_staff"
                        ),
                        "event_id": event_id,
                        "message": out_res.failure_reason,
                    }
                return {"status": "processed", "event_id": event_id}

    elif event_type in ("refund.created", "refund.processed", "refund.failed"):
        refund_entity = (payload_root.get("refund") or {}).get("entity") or {}
        from app.models.wallet import WalletTopup
        from app.services.stock_reservation_service import handle_razorpay_refund_webhook
        from app.services.wallet_service import credit_wallet

        handle_razorpay_refund_webhook(
            db,
            event_type=event_type,
            refund_entity=refund_entity,
            payment_entity=payment_entity,
        )
        # Also update WalletTopup refunds if this webhook belongs to a wallet top-up
        rf_pid = str(refund_entity.get("payment_id") or payment_entity.get("id") or "").strip()
        rf_rid = str(refund_entity.get("id") or "").strip()
        wtup = None
        if rf_rid:
            wtup = db.scalar(select(WalletTopup).where(WalletTopup.provider_refund_id == rf_rid).with_for_update())
        if wtup is None and rf_pid:
            wtup = db.scalar(select(WalletTopup).where(WalletTopup.razorpay_payment_id == rf_pid).with_for_update())
        if wtup is not None:
            if rf_rid:
                wtup.provider_refund_id = rf_rid
            if event_type == "refund.processed":
                wtup.status = "REFUNDED"
                wtup.failure_reason = None
            elif event_type == "refund.failed" and wtup.status == "REFUND_PROCESSING":
                credit_wallet(
                    db,
                    user_id=wtup.user_id,
                    amount=wtup.amount,
                    entry_type="refund",
                    reference=f"topup_refund_wh_restore:{wtup.id}:{rf_rid or event_id}",
                    description=f"Restored wallet balance after webhook refund.failed ({rf_rid or wtup.id})",
                )
                wtup.status = "CONFIRMED"
                wtup.failure_reason = str(refund_entity.get("error_description") or "Razorpay refund failed")[:255]
        evt.processed = True
        evt.processed_at = datetime.now(timezone.utc)
        db.commit()
        return {"status": "refund_webhook_processed", "event_id": event_id}

    elif event_type == "payment.failed" and rzp_order_id:
        from app.models.wallet import WalletTopup

        topup_fail = db.scalar(
            select(WalletTopup).where(WalletTopup.razorpay_order_id == rzp_order_id).with_for_update()
        )
        if topup_fail and topup_fail.status == "PENDING":
            topup_fail.status = "FAILED"
            topup_fail.failure_reason = payment_entity.get("error_description") or "Webhook payment failed"
            evt.processed = True
            evt.processed_at = datetime.now(timezone.utc)
            db.commit()
            return {"status": "processed", "event_id": event_id, "purpose": "wallet_topup"}
        pay_row_ro = _resolve_payment_by_provider_order(db, provider_order_id=rzp_order_id, provider="razorpay")
        if pay_row_ro:
            order = db.scalar(select(Order).where(Order.id == pay_row_ro.order_id).with_for_update())
            payment = db.scalar(select(Payment).where(Payment.id == pay_row_ro.id).with_for_update())
            if payment and payment.status == "PENDING" and order and order.status == "PAYMENT_PENDING":
                evt.processed = True
                evt.processed_at = datetime.now(timezone.utc)
                mark_payment_failed(
                    db,
                    order=order,
                    payment=payment,
                    reason=payment_entity.get("error_description") or "Webhook payment failed",
                )
                return {"status": "processed", "event_id": event_id}

    evt.processed = True
    evt.processed_at = datetime.now(timezone.utc)
    db.commit()
    return {"status": "processed", "event_id": event_id}


def mark_payment_failed(db: Session, *, order: Order, payment: Payment, reason: str) -> Order:
    if payment.status == "CONFIRMED":
        raise HTTPException(status_code=409, detail="Cannot mark an already confirmed payment as failed")
    was_pending = order.status in ("CREATED", "PAYMENT_PENDING")
    payment.status = "FAILED"
    payment.failure_reason = reason
    order.payment_status = "FAILED"

    resv = db.scalar(select(SlotReservation).where(SlotReservation.order_id == order.id))
    if resv and resv.status == "reserved":
        resv.status = "released"
        slot = db.scalar(select(PickupSlot).where(PickupSlot.id == resv.pickup_slot_id).with_for_update())
        if slot and slot.reserved_count > 0:
            slot.reserved_count -= 1
            safe_redis(lambda r: r.decr(f"cb:slot:{slot.id}:reserved"))

    if was_pending:
        transition_order_status(db, order, "PAYMENT_FAILED", reason=reason)
        try:
            from app.services.stock_reservation_service import release_reservation_for_order

            release_reservation_for_order(
                db,
                order_id=order.id,
                target_status="PAYMENT_FAILED",
                reason=reason,
                source="payment_failed",
            )
        except Exception:
            pass
    try:
        from app.services.stock_reservation_service import rollback_split_wallet_debit_if_any

        rollback_split_wallet_debit_if_any(db, order, reason=reason, source="payment_failed")
    except Exception:
        pass
    rollback_unpaid_incentives(db, order)

    db.add(
        PaymentTransaction(
            payment_id=payment.id,
            order_id=order.id,
            transaction_type="fail",
            amount=payment.amount,
            status="FAILED",
            raw_summary={"reason": reason},
        )
    )
    from app.services.event_engine_service import emit_event

    emit_event(
        db,
        event_type="analytics.updated",
        event_key=f"analytics.updated:pay_fail:{payment.id}",
        aggregate_type="payment",
        aggregate_id=str(payment.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={"order_id": str(order.id), "reason": "payment_failed"},
    )
    db.commit()
    try:
        from app.services.notification_service import notify_payment_failed

        notify_payment_failed(db, order, reason)
        db.commit()
    except Exception:
        db.rollback()
    return order


def record_razorpay_failure(
    db: Session,
    payload: RazorpayFailureRequest,
    *,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    staff_canteen_id: Optional[UUID] = None,
    guest_access_token: Optional[str] = None,
) -> OrderOut:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == payload.order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).with_for_update())
    if not payment:
        raise HTTPException(status_code=404, detail="Payment record not found")
    _authorize_payment_actor(
        order,
        user_id=user_id,
        is_staff=is_staff,
        staff_canteen_id=staff_canteen_id,
        guest_access_token=guest_access_token,
    )
    mark_payment_failed(db, order=order, payment=payment, reason=payload.reason)
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    return serialize_order(db, loaded)


def retry_online_payment(
    db: Session,
    order_id: UUID,
    method: str = "razorpay",
    *,
    user_id: Optional[UUID] = None,
    is_staff: bool = False,
    guest_access_token: Optional[str] = None,
) -> OrderOut:
    if method != "razorpay":
        raise HTTPException(status_code=400, detail="Only Razorpay is supported for online payment retry")
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    _authorize_payment_actor(order, user_id=user_id, is_staff=is_staff, guest_access_token=guest_access_token)
    if order.payment_status == "CONFIRMED":
        return serialize_order(db, order)
    if order.status in ("CANCELLED", "REJECTED"):
        raise HTTPException(status_code=409, detail="Cancelled or rejected orders cannot be retried")
    if (
        order.status == "PAYMENT_FAILED"
        and (getattr(order, "failure_reason", None) or "") == "Sorry, this item just sold out."
    ):
        raise HTTPException(
            status_code=409,
            detail="Sorry, this item just sold out. Please place a new order.",
        )

    canteen = db.get(Canteen, order.canteen_id)
    if not canteen or not canteen.allow_online_payment:
        raise HTTPException(status_code=400, detail="Online payment is disabled for this canteen")

    from app.services.menu_service import compute_schedule_availability_map

    food_ids = [oi.food_item_id for oi in order.items if oi.food_item_id]
    food_map = {f.id: f for f in db.scalars(select(FoodItem).where(FoodItem.id.in_(food_ids))).all()} if food_ids else {}
    slot_target_dt = None
    if order.pickup_slot_id:
        ps = db.get(PickupSlot, order.pickup_slot_id)
        if ps:
            slot_target_dt = datetime.combine(ps.slot_date, ps.start_time, tzinfo=get_college_tz())
    sched_map = compute_schedule_availability_map(db, food_ids, target_dt=slot_target_dt, food_items_map=food_map)
    requested_qty_by_food: dict[UUID, int] = {}
    for oi in order.items:
        if oi.food_item_id:
            requested_qty_by_food[oi.food_item_id] = requested_qty_by_food.get(oi.food_item_id, 0) + int(oi.quantity or 0)
    for oi in order.items:
        if not oi.food_item_id:
            continue
        food = food_map.get(oi.food_item_id)
        if not food or not food.is_active:
            raise HTTPException(status_code=400, detail=f"{oi.item_name} is no longer available")
        cat = db.get(FoodCategory, food.category_id)
        if not cat or not cat.is_active:
            raise HTTPException(status_code=400, detail=f"{oi.item_name}'s category is currently inactive")
        if not food.is_available or food.insufficient_ingredients:
            raise HTTPException(status_code=400, detail=f"{food.name} is currently out of stock or unavailable")
        if food.available_portions is not None and requested_qty_by_food.get(food.id, 0) > food.available_portions:
            raise HTTPException(status_code=400, detail=f"Only {food.available_portions} left of {food.name}.")
        if not sched_map.get(food.id, True):
            raise HTTPException(status_code=400, detail=f"{food.name} is outside its scheduled serving hours or validity period")

    if order.status == "PAYMENT_FAILED":
        if order.pickup_slot_id:
            resv = db.scalar(select(SlotReservation).where(SlotReservation.order_id == order.id).with_for_update())
            if resv and resv.status == "released":
                slot = db.scalar(select(PickupSlot).where(PickupSlot.id == resv.pickup_slot_id).with_for_update())
                if not slot or not slot.is_active or slot.reserved_count >= slot.capacity:
                    raise HTTPException(status_code=409, detail="Selected pickup slot is now full; please place a new order")
                slot.reserved_count += 1
                resv.status = "reserved"
                resv.expires_at = datetime.now(timezone.utc) + timedelta(minutes=15)
                safe_redis(lambda r: r.incr(f"cb:slot:{slot.id}:reserved"))
        from app.services.stock_reservation_service import re_reserve_stock_for_retry

        re_reserve_stock_for_retry(db, order=order)
        order.status = "PAYMENT_PENDING"
        order.payment_status = "PENDING"
        order.failure_reason = None
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status="PAYMENT_FAILED",
                to_status="PAYMENT_PENDING",
                changed_by_user_id=user_id,
                reason="Customer initiated Razorpay payment retry",
            )
        )

    order.payment_method = "razorpay"
    rzp = razorpay_gateway.create_order(
        amount_inr=order.total_amount,
        receipt_ref=f"{order.order_number}-R",
        notes={"order_number": order.order_number},
    )
    provider_order_id = rzp["id"]
    gateway_meta: dict[str, Any] = {
        "razorpay_order_id": provider_order_id,
        "amount_paise": rzp.get("amount"),
        "currency": rzp.get("currency", "INR"),
    }

    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).with_for_update())
    if not payment:
        payment = Payment(
            order_id=order.id,
            provider="razorpay",
            method="razorpay",
            provider_order_id=provider_order_id,
            amount=order.total_amount,
            currency="INR",
            status="PENDING",
            gateway_metadata=gateway_meta,
        )
        db.add(payment)
    else:
        existing_meta = dict(payment.gateway_metadata or {})
        prev_orders = list(existing_meta.get("previous_provider_orders") or [])
        if payment.provider_order_id and payment.provider_order_id != provider_order_id:
            prev_orders.append(
                {
                    "provider": payment.provider,
                    "provider_order_id": payment.provider_order_id,
                    "replaced_at": datetime.now(timezone.utc).isoformat(),
                }
            )
        if prev_orders:
            gateway_meta["previous_provider_orders"] = prev_orders[-10:]
        payment.provider = "razorpay"
        payment.method = "razorpay"
        payment.provider_order_id = provider_order_id
        payment.status = "PENDING"
        payment.failure_reason = None
        payment.gateway_metadata = gateway_meta
    db.flush()
    db.add(
        PaymentTransaction(
            payment_id=payment.id,
            order_id=order.id,
            transaction_type="retry_initiate",
            amount=order.total_amount,
            status="PENDING",
            external_reference=provider_order_id,
        )
    )
    db.commit()
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    return serialize_order(db, loaded)


def collect_counter_payment(db: Session, payload: CounterPaymentCollectRequest, cashier_user_id: UUID) -> OrderOut:
    if payload.payment_method in ("cash", "pay_at_pickup"):
        raise HTTPException(status_code=400, detail="Cash and Pay-at-Pickup are disabled. Collect via UPI POS or Card POS.")
    order = db.scalar(select(Order).where(Order.id == payload.order_id).with_for_update())
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status in ("CANCELLED", "REJECTED", "PAYMENT_FAILED"):
        raise HTTPException(status_code=409, detail=f"Cannot collect payment for {order.status} order")

    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).with_for_update())
    if not payment:
        payment = Payment(
            order_id=order.id,
            provider="counter_pos",
            method=payload.payment_method,
            amount=order.total_amount,
            status="PENDING",
        )
        db.add(payment)
        db.flush()

    ref = payload.external_reference or f"POS-{order.order_number}"
    return _finalize_confirmed_payment(
        db,
        order=order,
        payment=payment,
        provider_payment_id=ref,
        payment_method=payload.payment_method,
        payment_reference=ref,
        actor_user_id=cashier_user_id,
        raw_summary={"collected_by": str(cashier_user_id), "method": payload.payment_method},
    )


def pay_order_with_wallet(db: Session, *, order_id: UUID, user_id: UUID) -> OrderOut:
    """
    Pay for an order using the logged-in user's spend-only wallet.
    Stock deduction and wallet debit occur in the SAME database transaction:
    - If stock is insufficient -> order fails with 'Sorry, this item just sold out.'; wallet untouched.
    - If wallet balance is insufficient -> stock savepoint is rolled back; HTTP 400 raised; zero stock lost.
    - If both succeed -> order confirmed, token/QR/receipt generated, committed atomically.
    """
    from app.services.inventory_service import SOLD_OUT_MESSAGE, try_deduct_stock_for_order_atomic
    from app.services.wallet_service import debit_wallet

    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.is_guest or order.customer_id != user_id:
        raise HTTPException(status_code=403, detail="Only the signed-in order owner can pay with wallet.")
    if order.status in ("CANCELLED", "REJECTED"):
        raise HTTPException(status_code=409, detail=f"Cannot pay for a {order.status} order.")

    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).with_for_update())
    if not payment:
        payment = Payment(
            order_id=order.id,
            provider="wallet",
            method="wallet",
            amount=order.total_amount,
            currency="INR",
            status="PENDING",
        )
        db.add(payment)
        db.flush()

    if order.payment_status == "CONFIRMED" and payment.status == "CONFIRMED":
        return serialize_order(db, order)
    if order.status == "PAYMENT_FAILED" and (getattr(order, "failure_reason", None) or "") == SOLD_OUT_MESSAGE:
        return serialize_order(db, order)

    # Step 1: Atomic stock deduction (FoodItem sorted -> InventoryItem sorted) inside savepoint
    stock_ok, stock_err = try_deduct_stock_for_order_atomic(db, order, actor_user_id=user_id)
    if not stock_ok:
        fail_msg = stock_err or SOLD_OUT_MESSAGE
        if order.status in ("CREATED", "PAYMENT_PENDING"):
            transition_order_status(db, order, "PAYMENT_FAILED", actor_user_id=user_id, reason=fail_msg)
        order.payment_status = "FAILED"
        order.failure_reason = fail_msg
        payment.status = "FAILED"
        payment.failure_reason = fail_msg
        resv = db.scalar(select(SlotReservation).where(SlotReservation.order_id == order.id))
        if resv and resv.status == "reserved":
            resv.status = "released"
            slot = db.scalar(select(PickupSlot).where(PickupSlot.id == resv.pickup_slot_id).with_for_update())
            if slot and slot.reserved_count > 0:
                slot.reserved_count -= 1
                safe_redis(lambda r: r.decr(f"cb:slot:{slot.id}:reserved"))
        db.commit()
        db.expire_all()
        loaded = db.scalar(
            select(Order)
            .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
            .where(Order.id == order_id)
        )
        return serialize_order(db, loaded)

    # Step 2: Atomic wallet debit in the SAME transaction — rollback everything if insufficient balance!
    wallet_ref = f"order:{order.id}"
    try:
        debit_wallet(
            db,
            user_id=user_id,
            amount=payment.amount,
            entry_type="purchase",
            reference=wallet_ref,
            order_id=order.id,
            payment_id=payment.id,
            description=f"Wallet payment for order {order.order_number}",
        )
    except HTTPException:
        db.rollback()
        raise

    now = datetime.now(timezone.utc)
    payment.provider = "wallet"
    payment.method = "wallet"
    payment.status = "CONFIRMED"
    payment.provider_payment_id = wallet_ref
    payment.payment_reference = wallet_ref
    payment.confirmed_at = now
    payment.recorded_by_user_id = user_id

    db.add(
        PaymentTransaction(
            payment_id=payment.id,
            order_id=order.id,
            transaction_type="wallet_debit",
            amount=payment.amount,
            status="CONFIRMED",
            external_reference=wallet_ref,
            raw_summary={"payment_method": "wallet"},
        )
    )

    order.payment_status = "CONFIRMED"
    order.payment_method = "wallet"
    order.failure_reason = None
    if order.paid_at is None:
        order.paid_at = now
    if order.prep_deadline_at is None:
        order.prep_deadline_at = now + timedelta(minutes=30)
    est_mins = max(1, int(order.estimated_prep_minutes or 12))
    dynamic_eta = now + timedelta(minutes=est_mins)
    order.estimated_pickup_at = dynamic_eta if dynamic_eta < order.prep_deadline_at else order.prep_deadline_at

    if order.counter_id is None or (order.location_qr_id is None and order.order_channel != "pos"):
        from app.services.queue_service import select_optimal_counter

        total_qty = sum(int(it.quantity or 1) for it in (order.items or []))
        is_express_eligible = total_qty <= 3 and int(order.estimated_prep_minutes or 12) <= 6
        assigned_counter_id, assign_reason = select_optimal_counter(
            db,
            canteen_id=order.canteen_id,
            is_express_eligible=is_express_eligible,
            lock_for_assignment=True,
        )
        order.counter_id = assigned_counter_id
        db.add(
            OrderStatusHistory(
                order_id=order.id,
                from_status=order.status,
                to_status=order.status,
                changed_by_user_id=user_id,
                reason=f"Counter auto-assigned ({assign_reason})",
                metadata_json={"event": "counter_assigned", "counter_id": str(order.counter_id), "reason": assign_reason},
            )
        )

    if order.status in ("CREATED", "PAYMENT_PENDING", "PAYMENT_FAILED"):
        transition_order_status(
            db,
            order,
            "PAYMENT_CONFIRMED",
            actor_user_id=user_id,
            reason="Wallet payment confirmed atomically",
            metadata={"event": "payment_verified", "payment_method": "wallet"},
        )
    if order.status == "PAYMENT_CONFIRMED":
        transition_order_status(
            db,
            order,
            "PLACED",
            actor_user_id=user_id,
            reason="Order entered kitchen queue automatically",
            metadata={"event": "order_queued", "counter_id": str(order.counter_id)},
        )

    token, qr = generate_token_and_qr_for_confirmed_order(db, order)
    receipt = create_receipt_for_order(db, order, token, qr, payment)
    ensure_customer_receipt_print_job(db, order, receipt, payment=payment, actor_user_id=user_id)
    kitchen_print_job = ensure_kitchen_receipt_print_job(db, order, receipt, payment=payment, actor_user_id=user_id)
    try:
        from app.services.invoice_service import ensure_invoice_for_order

        ensure_invoice_for_order(db, order, payment=payment)
    except ImportError:
        pass

    record_audit_log(
        db,
        action="payment.wallet_confirmed",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=user_id,
        details={"payment_reference": wallet_ref, "pickup_token": token.token_code, "amount": str(payment.amount)},
    )
    canteen_id_val = order.canteen_id
    order_number_val = order.order_number
    token_code_val = token.token_code
    db.commit()
    invalidate_board_and_queue(canteen_id_val)
    emit_order_event_sync(
        str(canteen_id_val),
        str(order_id),
        "order.placed",
        {
            "order_number": order_number_val,
            "pickup_token": token_code_val,
            "status": "PLACED",
            "payment_method": "wallet",
            "kitchen_print_job_id": str(kitchen_print_job.id) if kitchen_print_job else None,
        },
    )
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
    )
    return serialize_order(db, loaded)


    return serialize_order(db, loaded)


def initiate_split_payment(
    db: Session,
    *,
    order_id: UUID,
    user_id: UUID,
    wallet_amount: Optional[Decimal] = None,
) -> OrderOut:
    """
    Atomic Split Payment: Wallet + Razorpay.
    - Order total e.g. ₹200, wallet balance e.g. ₹120 -> debits ₹120 atomically,
      creates Razorpay order for exact remaining ₹80.
    - If wallet covers full order total -> delegates cleanly to `pay_order_with_wallet`.
    - If Razorpay order creation fails -> restores wallet debit immediately & idempotently.
    - If Razorpay payment later fails/expires -> `mark_payment_failed` / expiry sweeper restores wallet debit.
    """
    from app.services.wallet_service import debit_wallet, get_or_create_wallet

    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.is_guest or order.customer_id != user_id:
        raise HTTPException(status_code=403, detail="Only the signed-in order owner can use split payment.")
    if order.payment_status == "CONFIRMED":
        return serialize_order(db, order)
    if order.status in ("CANCELLED", "REJECTED", "PAYMENT_EXCEPTION"):
        raise HTTPException(status_code=409, detail=f"Cannot pay for a {order.status} order.")

    # Idempotent retry if split wallet portion was already debited for this order
    already_applied = Decimal(str(getattr(order, "wallet_amount_applied", Decimal("0.00")) or "0.00")).quantize(
        Decimal("0.01")
    )
    if already_applied > Decimal("0.00"):
        return serialize_order(db, order)

    wallet = get_or_create_wallet(db, user_id, for_update=True)
    order_total = Decimal(str(order.total_amount)).quantize(Decimal("0.01"))
    avail_balance = Decimal(str(wallet.balance)).quantize(Decimal("0.01"))
    if avail_balance <= Decimal("0.00"):
        raise HTTPException(status_code=400, detail="Your wallet balance is ₹0.00. Pay via Razorpay directly.")

    if wallet_amount is not None:
        req_wallet = Decimal(str(wallet_amount)).quantize(Decimal("0.01"))
        if req_wallet <= Decimal("0.00"):
            raise HTTPException(status_code=400, detail="wallet_amount must be greater than zero")
        if req_wallet > avail_balance:
            raise HTTPException(
                status_code=400,
                detail=f"Insufficient wallet balance (available: ₹{avail_balance:.2f}, requested: ₹{req_wallet:.2f})",
            )
        wallet_to_debit = min(req_wallet, order_total)
    else:
        wallet_to_debit = min(avail_balance, order_total)

    if wallet_to_debit >= order_total:
        return pay_order_with_wallet(db, order_id=order_id, user_id=user_id)

    remaining_razorpay = (order_total - wallet_to_debit).quantize(Decimal("0.01"))
    if remaining_razorpay < Decimal("1.00"):
        raise HTTPException(
            status_code=400,
            detail="Remaining Razorpay amount must be at least ₹1.00 (adjust wallet amount or pay full order with wallet).",
        )

    split_ref = f"split_debit:{order.id}"
    payment = db.scalar(select(Payment).where(Payment.order_id == order.id).with_for_update())
    if not payment:
        payment = Payment(
            order_id=order.id,
            provider="razorpay",
            method="wallet_razorpay_split",
            amount=remaining_razorpay,
            currency="INR",
            status="PENDING",
        )
        db.add(payment)
        db.flush()

    debit_wallet(
        db,
        user_id=user_id,
        amount=wallet_to_debit,
        entry_type="purchase",
        reference=split_ref,
        order_id=order.id,
        payment_id=payment.id,
        description=f"Split wallet portion for {order.order_number} (remaining ₹{remaining_razorpay:.2f} via Razorpay)",
        metadata_json={"split": True, "order_total": str(order_total), "razorpay_remaining": str(remaining_razorpay)},
    )

    order.wallet_amount_applied = wallet_to_debit
    order.wallet_debit_reference = split_ref
    order.payment_method = "razorpay"
    payment.provider = "razorpay"
    payment.method = "wallet_razorpay_split"
    payment.amount = remaining_razorpay
    payment.status = "PENDING"
    payment.failure_reason = None

    order_number_saved = order.order_number
    payment_id_saved = payment.id
    order_id_saved = order.id
    # Commit wallet debit BEFORE calling Razorpay so zero DB locks are held during network IO!
    db.commit()

    try:
        rzp = razorpay_gateway.create_order(
            amount_inr=remaining_razorpay,
            receipt_ref=f"{order_number_saved}-S",
            notes={
                "order_number": order_number_saved,
                "split_wallet_amount": str(wallet_to_debit),
                "razorpay_amount": str(remaining_razorpay),
            },
        )
        provider_order_id = rzp["id"]
    except Exception as gw_exc:
        comp_order = db.scalar(select(Order).where(Order.id == order_id_saved).with_for_update())
        if comp_order is not None:
            from app.services.stock_reservation_service import rollback_split_wallet_debit_if_any

            rollback_split_wallet_debit_if_any(
                db,
                comp_order,
                reason=f"Razorpay order creation failed: {str(gw_exc)[:180]}",
                source="split_gateway_error",
            )
            comp_order.wallet_amount_applied = Decimal("0.00")
            comp_order.wallet_debit_reference = None
            comp_pay = db.get(Payment, payment_id_saved)
            if comp_pay is not None:
                comp_pay.amount = order_total
                comp_pay.method = "razorpay"
            db.commit()
        raise HTTPException(
            status_code=502,
            detail="Payment gateway unavailable. Your wallet debit has been restored automatically.",
        ) from gw_exc

    upd_pay = db.scalar(select(Payment).where(Payment.id == payment_id_saved).with_for_update())
    if upd_pay is not None:
        upd_pay.provider_order_id = provider_order_id
        upd_pay.gateway_metadata = {
            "razorpay_order_id": provider_order_id,
            "amount_paise": int((remaining_razorpay * 100).quantize(Decimal("1"))),
            "currency": "INR",
            "split_wallet_amount": str(wallet_to_debit),
        }
    db.add(
        PaymentTransaction(
            payment_id=payment_id_saved,
            order_id=order_id_saved,
            transaction_type="split_initiate",
            amount=remaining_razorpay,
            status="PENDING",
            external_reference=provider_order_id,
            raw_summary={"wallet_amount_applied": str(wallet_to_debit), "razorpay_remaining": str(remaining_razorpay)},
        )
    )
    record_audit_log(
        db,
        action="payment.split_initiated",
        entity_type="order",
        entity_id=order_number_saved,
        actor_user_id=user_id,
        details={
            "wallet_amount": str(wallet_to_debit),
            "razorpay_amount": str(remaining_razorpay),
            "razorpay_order_id": provider_order_id,
        },
    )
    db.commit()
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id_saved)
    )
    return serialize_order(db, loaded)


def reconcile_payment(db: Session, payload: ReconcileRequest, actor_user_id: UUID) -> PaymentReconciliation:
    payment = db.get(Payment, payload.payment_id)
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    discrepancy = (payment.amount - payload.settled_amount).quantize(Decimal("0.01"))
    rec_status = "matched" if discrepancy == Decimal("0.00") else "discrepancy"
    disc_type = "none" if discrepancy == Decimal("0.00") else "amount_mismatch"
    now = datetime.now(timezone.utc)

    rec = db.scalar(select(PaymentReconciliation).where(PaymentReconciliation.payment_id == payment.id))
    if rec:
        rec.gateway_provider = payment.provider
        rec.gateway_settlement_id = payload.gateway_settlement_id or rec.gateway_settlement_id
        rec.gateway_reference = payment.payment_reference or payment.provider_order_id
        rec.expected_amount = payment.amount
        rec.settled_amount = payload.settled_amount
        rec.discrepancy_amount = discrepancy
        rec.gateway_fee = payload.gateway_fee
        rec.status = rec_status
        rec.reconciliation_source = "manual"
        rec.discrepancy_type = disc_type
        rec.reconciled_at = now
        rec.reconciled_by_user_id = actor_user_id
        rec.notes = payload.notes
    else:
        rec = PaymentReconciliation(
            payment_id=payment.id,
            order_id=payment.order_id,
            gateway_provider=payment.provider,
            gateway_settlement_id=payload.gateway_settlement_id,
            gateway_reference=payment.payment_reference or payment.provider_order_id,
            expected_amount=payment.amount,
            settled_amount=payload.settled_amount,
            discrepancy_amount=discrepancy,
            gateway_fee=payload.gateway_fee,
            status=rec_status,
            reconciliation_source="manual",
            discrepancy_type=disc_type,
            reconciled_at=now,
            reconciled_by_user_id=actor_user_id,
            notes=payload.notes,
        )
        db.add(rec)

    record_audit_log(
        db,
        action="payment.reconciled",
        entity_type="payment",
        entity_id=str(payment.id),
        actor_user_id=actor_user_id,
        details={
            "status": rec_status,
            "discrepancy": str(discrepancy),
            "settlement_id": payload.gateway_settlement_id,
        },
    )
    db.commit()
    db.refresh(rec)
    return rec
