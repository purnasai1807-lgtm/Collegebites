import re
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from urllib.parse import unquote
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.cache import NS_BOARD, cache_manager, invalidate_board_and_queue
from app.core.security import sha256_hex, verify_signed_kitchen_qr_token_format, verify_signed_qr_token_format
from app.core.time_utils import today_college
from app.models.auth import User
from app.models.college import Canteen, Counter, KitchenStation
from app.models.order import Order, OrderItem, OrderStatusHistory, SlotReservation
from app.models.payment import (
    OrderHandoverRecord,
    OrderQRCode,
    Payment,
    PickupToken,
    QRVerificationEvent,
)
from app.schemas.operations import (
    DigitalBoardResponse,
    HandoverConfirmRequest,
    OperationalTokenBoardResponse,
    OperationalTokenCard,
    PickupQRExtendRequest,
    PickupVerifyRequest,
    PickupVerifyResponse,
    PublicBoardCounterColumn,
    PublicBoardTokenItem,
    PublicPickupBoardResponse,
    TokenBoardItem,
    TokenBoardOrderItemDetail,
)
from app.services import security_service
from app.services.audit_service import record_audit_log
from app.services.order_service import transition_order_status
from app.services.token_service import compute_effective_qr_expiry, is_pickup_qr_expired
from app.websockets import emit_order_event_sync

_SIGNED_CB_TOKEN_RE = re.compile(r"(CB(?:QR|K)\.[A-Za-z0-9_-]+\.[0-9a-fA-F]+)")


def _looks_like_qr_payload(val: Optional[str]) -> bool:
    if not val:
        return False
    decoded = unquote(val.strip())
    upper = decoded.upper()
    return (
        "CBQR." in upper
        or "CBK." in upper
        or "#TOKEN=" in upper
        or "?TOKEN=" in upper
        or "/PICKUP/VERIFY" in upper
    )


def _extract_qr_token(raw_payload: str) -> str:
    txt = unquote((raw_payload or "").strip()).strip().strip("\"'")
    match = _SIGNED_CB_TOKEN_RE.search(txt)
    if match:
        return match.group(1)
    if "#token=" in txt:
        return txt.split("#token=", 1)[1].split("&", 1)[0].strip()
    if "token=" in txt:
        return txt.split("token=", 1)[1].split("&", 1)[0].strip()
    return txt


def _log_verification(
    db: Session,
    *,
    order: Optional[Order],
    token_row: Optional[PickupToken],
    staff_user_id: UUID,
    canteen_id: Optional[UUID],
    counter_id: Optional[UUID],
    method: str,
    presented: Optional[str],
    result_code: str,
    is_valid: bool,
    details: str,
) -> None:
    masked = (presented[:12] + "...") if presented and len(presented) > 12 else presented
    db.add(
        QRVerificationEvent(
            order_id=order.id if order else None,
            pickup_token_id=token_row.id if token_row else None,
            staff_user_id=staff_user_id,
            canteen_id=canteen_id,
            counter_id=counter_id,
            verification_method=method,
            presented_code_masked=masked,
            result_code=result_code,
            is_valid=is_valid,
            details=details,
        )
    )
    if not is_valid:
        security_service.record_qr_fraud_if_applicable(
            db,
            order=order,
            canteen_id=canteen_id,
            staff_user_id=staff_user_id,
            method=method,
            presented=presented,
            result_code=result_code,
        )
    db.commit()


def verify_pickup(db: Session, payload: PickupVerifyRequest, staff_user_id: UUID) -> PickupVerifyResponse:
    """
    Verify QR code, manual pickup token, or order number WITHOUT marking the order completed.
    Never exposes private order details for invalid/unrecognized QR codes.
    """
    order: Optional[Order] = None
    token_row: Optional[PickupToken] = None
    qr_rec: Optional[OrderQRCode] = None
    method = "qr_scan"
    presented = ""
    now = datetime.now(timezone.utc)

    # Auto-promote CBQR / CBK payloads even if scanned while the UI was on Token or Order mode
    effective_qr_payload = payload.qr_payload
    if not effective_qr_payload and _looks_like_qr_payload(payload.pickup_token):
        effective_qr_payload = payload.pickup_token
    elif not effective_qr_payload and _looks_like_qr_payload(payload.order_number):
        effective_qr_payload = payload.order_number

    if effective_qr_payload:
        method = "qr_scan"
        raw_token = _extract_qr_token(effective_qr_payload)
        presented = raw_token
        if verify_signed_kitchen_qr_token_format(raw_token):
            _log_verification(
                db,
                order=None,
                token_row=None,
                staff_user_id=staff_user_id,
                canteen_id=payload.canteen_id,
                counter_id=payload.counter_id,
                method=method,
                presented=presented,
                result_code="WRONG_QR_TYPE",
                is_valid=False,
                details="Kitchen completion QR scanned at pickup counter instead of Customer Pickup QR",
            )
            return PickupVerifyResponse(
                valid=False,
                can_handover=False,
                verification_status="INVALID",
                result_code="WRONG_QR_TYPE",
                message="This is a Kitchen QR (CBK). Ask the customer to show their Pickup QR code.",
            )
        if not verify_signed_qr_token_format(raw_token):
            _log_verification(
                db,
                order=None,
                token_row=None,
                staff_user_id=staff_user_id,
                canteen_id=payload.canteen_id,
                counter_id=payload.counter_id,
                method=method,
                presented=presented,
                result_code="INVALID_QR",
                is_valid=False,
                details="QR token signature format failed",
            )
            return PickupVerifyResponse(
                valid=False,
                can_handover=False,
                verification_status="INVALID",
                result_code="INVALID_QR",
                message="Invalid or tampered QR code.",
            )
        token_hash = sha256_hex(raw_token)
        qr_rec = db.scalar(select(OrderQRCode).where(OrderQRCode.token_hash == token_hash))
        if not qr_rec:
            _log_verification(
                db,
                order=None,
                token_row=None,
                staff_user_id=staff_user_id,
                canteen_id=payload.canteen_id,
                counter_id=payload.counter_id,
                method=method,
                presented=presented,
                result_code="INVALID_QR",
                is_valid=False,
                details="QR token not found",
            )
            return PickupVerifyResponse(
                valid=False,
                can_handover=False,
                verification_status="INVALID",
                result_code="INVALID_QR",
                message="QR code is invalid or was replaced.",
            )
        order = db.scalar(
            select(Order)
            .options(selectinload(Order.items).selectinload(OrderItem.customizations))
            .where(Order.id == qr_rec.order_id)
        )
        token_row = db.get(PickupToken, qr_rec.pickup_token_id)
        if not order:
            _log_verification(
                db,
                order=None,
                token_row=token_row,
                staff_user_id=staff_user_id,
                canteen_id=payload.canteen_id,
                counter_id=payload.counter_id,
                method=method,
                presented=presented,
                result_code="ORDER_NOT_FOUND",
                is_valid=False,
                details="Order record missing for QR code",
            )
            return PickupVerifyResponse(
                valid=False,
                can_handover=False,
                verification_status="ORDER_NOT_FOUND",
                result_code="ORDER_NOT_FOUND",
                message="No matching order exists for this QR record.",
            )
        if qr_rec.order_id != order.id or (token_row and token_row.order_id != order.id):
            _log_verification(
                db,
                order=None,
                token_row=None,
                staff_user_id=staff_user_id,
                canteen_id=payload.canteen_id,
                counter_id=payload.counter_id,
                method=method,
                presented=presented,
                result_code="INVALID_QR",
                is_valid=False,
                details="QR token binding mismatch with order or pickup token",
            )
            return PickupVerifyResponse(
                valid=False,
                can_handover=False,
                verification_status="INVALID",
                result_code="INVALID_QR",
                message="QR code does not match a valid order binding.",
            )
        is_completed_order = bool(
            order.status == "COMPLETED"
            or db.scalar(select(OrderHandoverRecord.id).where(OrderHandoverRecord.order_id == order.id)) is not None
        )
        is_cancelled_order = bool(order.status in ("CANCELLED", "REJECTED"))
        if not is_completed_order and not is_cancelled_order and qr_rec.revoked_at is not None:
            _log_verification(
                db,
                order=None,
                token_row=None,
                staff_user_id=staff_user_id,
                canteen_id=payload.canteen_id,
                counter_id=payload.counter_id,
                method=method,
                presented=presented,
                result_code="INVALID_QR",
                is_valid=False,
                details="QR token administratively revoked",
            )
            return PickupVerifyResponse(
                valid=False,
                can_handover=False,
                verification_status="INVALID",
                result_code="INVALID_QR",
                message="QR code has been revoked by canteen administration.",
            )

    elif payload.pickup_token:
        method = "manual_token"
        presented = payload.pickup_token.strip().upper()
        # Allow short numeric entry (e.g. "0001", "1", "10000") matching today's IST sequence number
        numeric_seq = int(presented) if presented.isdigit() and int(presented) > 0 else None
        today_ist = today_college()
        token_match = (
            (PickupToken.token_code == presented)
            | ((PickupToken.sequence_number == numeric_seq) & (PickupToken.service_date == today_ist))
            if numeric_seq is not None
            else (PickupToken.token_code == presented)
        )
        active_stmt = (
            select(PickupToken)
            .join(Order, Order.id == PickupToken.order_id)
            .where(
                token_match,
                Order.status.in_(("PLACED", "ACCEPTED", "PREPARING", "READY")),
            )
        )
        if payload.canteen_id:
            active_stmt = active_stmt.where(PickupToken.canteen_id == payload.canteen_id)
        token_row = db.scalar(active_stmt.order_by(PickupToken.created_at.desc()))
        if not token_row:
            stmt = select(PickupToken).where(token_match, PickupToken.service_date == today_ist)
            if payload.canteen_id:
                stmt = stmt.where(PickupToken.canteen_id == payload.canteen_id)
            token_row = db.scalar(stmt.order_by(PickupToken.created_at.desc()))
        if token_row:
            order = db.scalar(
                select(Order)
                .options(selectinload(Order.items).selectinload(OrderItem.customizations))
                .where(Order.id == token_row.order_id)
            )
            if order:
                qr_rec = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id))
    elif payload.order_number:
        method = "order_number"
        presented = payload.order_number.strip().upper()
        order = db.scalar(
            select(Order)
            .options(selectinload(Order.items).selectinload(OrderItem.customizations))
            .where(Order.order_number == presented)
        )
        if order:
            token_row = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
            qr_rec = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id))
    else:
        raise HTTPException(status_code=400, detail="Provide qr_payload, pickup_token, or order_number")

    if not order:
        _log_verification(
            db,
            order=None,
            token_row=None,
            staff_user_id=staff_user_id,
            canteen_id=payload.canteen_id,
            counter_id=payload.counter_id,
            method=method,
            presented=presented,
            result_code="ORDER_NOT_FOUND",
            is_valid=False,
            details="No matching order found",
        )
        return PickupVerifyResponse(
            valid=False,
            can_handover=False,
            verification_status="ORDER_NOT_FOUND",
            result_code="ORDER_NOT_FOUND",
            message="No matching order or pickup token exists.",
        )

    canteen = db.get(Canteen, order.canteen_id)
    counter = db.get(Counter, order.counter_id) if order.counter_id else None
    eff_qr_expires = compute_effective_qr_expiry(order, qr_rec)
    items_list = [
        {
            "item_name": it.item_name,
            "variant_name": it.variant_name,
            "quantity": it.quantity,
            "special_instructions": it.special_instructions,
            "customizations": [f"{c.option_name}: {c.option_value}" for c in it.customizations],
        }
        for it in order.items
    ]

    def _resp(
        valid: bool,
        can_handover: bool,
        v_status: str,
        code: str,
        msg: str,
        *,
        prev_ho: Optional[datetime] = None,
        can_extend: bool = False,
    ) -> PickupVerifyResponse:
        _log_verification(
            db,
            order=order,
            token_row=token_row,
            staff_user_id=staff_user_id,
            canteen_id=order.canteen_id,
            counter_id=payload.counter_id or order.counter_id,
            method=method,
            presented=presented,
            result_code=code,
            is_valid=valid,
            details=msg,
        )
        return PickupVerifyResponse(
            valid=valid,
            can_handover=can_handover,
            verification_status=v_status,
            result_code=code,
            message=msg,
            order_id=order.id,
            order_number=order.order_number,
            pickup_token=token_row.token_code if token_row else None,
            order_status=order.status,
            payment_status=order.payment_status,
            canteen_name=canteen.name if canteen else None,
            counter_id=order.counter_id,
            counter_name=counter.name if counter else None,
            previous_handover_at=prev_ho,
            qr_expires_at=eff_qr_expires,
            qr_extended_until=qr_rec.extended_until if qr_rec else None,
            qr_extension_reason=qr_rec.extension_reason if qr_rec else None,
            is_kitchen_delayed=bool(order.is_delayed or (order.delayed_minutes or 0) > 0),
            can_extend_qr=can_extend,
            items=(
                items_list
                if valid or code in ("ORDER_NOT_READY", "WRONG_COUNTER", "ALREADY_COLLECTED", "EXPIRED")
                else []
            ),
        )

    if order.status in ("CANCELLED", "REJECTED"):
        return _resp(
            False,
            False,
            "INVALID",
            "CANCELLED_OR_REJECTED",
            f"Order has been {order.status.lower()}. Reject pickup.",
        )

    verified_pay = db.scalar(select(Payment.id).where(Payment.order_id == order.id, Payment.status == "CONFIRMED"))
    if order.payment_status != "CONFIRMED" or not verified_pay:
        return _resp(
            False,
            False,
            "PAYMENT_FAILED",
            "PAYMENT_FAILED",
            "Payment is not verified for this order. Reject pickup.",
        )

    existing_ho = db.scalar(select(OrderHandoverRecord).where(OrderHandoverRecord.order_id == order.id))
    if order.status == "COMPLETED" or existing_ho:
        prev_time = existing_ho.handed_over_at if existing_ho else order.completed_at
        return _resp(
            False,
            False,
            "ALREADY_COLLECTED",
            "ALREADY_COLLECTED",
            "Order has already been handed over. Duplicate collection blocked.",
            prev_ho=prev_time,
        )

    if qr_rec and qr_rec.revoked_at is not None:
        return _resp(
            False,
            False,
            "INVALID",
            "INVALID_QR",
            "Pickup QR has been revoked by canteen administration.",
        )

    if payload.canteen_id and payload.canteen_id != order.canteen_id:
        return _resp(
            False,
            False,
            "WRONG_CANTEEN",
            "WRONG_CANTEEN",
            f"Wrong canteen. Order belongs to {canteen.name if canteen else 'another canteen'}.",
        )

    if payload.counter_id and payload.counter_id != order.counter_id:
        return _resp(
            False,
            False,
            "WRONG_COUNTER",
            "WRONG_COUNTER",
            f"Wrong counter. Direct customer to {counter.name if counter else 'assigned counter'}.",
        )

    if order.status != "READY":
        return _resp(
            False,
            False,
            "NOT_READY",
            "ORDER_NOT_READY",
            f"Order is still being prepared (status: {order.status}). Collection is blocked until READY.",
        )

    if is_pickup_qr_expired(order, qr_rec, now=now):
        return _resp(
            False,
            False,
            "EXPIRED",
            "EXPIRED",
            "QR 30-minute validity period has ended. Verify customer identity and grant an authorized delay extension with a reason to proceed.",
            can_extend=True,
        )

    return _resp(True, True, "VALID", "VALID_ORDER", "Order verified and READY for pickup handover.")


def extend_order_pickup_qr(
    db: Session,
    *,
    order_id: UUID,
    payload: PickupQRExtendRequest,
    staff_user_id: UUID,
    scoped_canteen_id: Optional[UUID] = None,
    scoped_counter_id: Optional[UUID] = None,
) -> PickupVerifyResponse:
    """
    Authorized delay/extension mechanism for late pickups or kitchen delays beyond 30 minutes.
    Preserves cryptographic QR binding, enforces canteen/counter RBAC, and records the staff actor and reason.
    """
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if scoped_canteen_id and order.canteen_id != scoped_canteen_id:
        raise HTTPException(status_code=403, detail="Not authorized for this canteen")
    eff_counter_lock = scoped_counter_id or payload.counter_id
    if scoped_counter_id and order.counter_id != scoped_counter_id:
        counter = db.get(Counter, order.counter_id) if order.counter_id else None
        raise HTTPException(
            status_code=409,
            detail=f"Wrong counter. Order belongs to {counter.name if counter else 'another counter'}",
        )
    if order.payment_status != "CONFIRMED":
        raise HTTPException(status_code=409, detail="Cannot extend QR for an unpaid order")
    existing_ho = db.scalar(select(OrderHandoverRecord).where(OrderHandoverRecord.order_id == order.id))
    if order.status == "COMPLETED" or existing_ho:
        raise HTTPException(status_code=409, detail="Order has already been collected")
    if order.status in ("CANCELLED", "REJECTED"):
        raise HTTPException(status_code=409, detail=f"Cannot extend QR for {order.status.lower()} order")

    qr_rec = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id).with_for_update())
    if not qr_rec:
        raise HTTPException(status_code=404, detail="Pickup QR record not found for order")
    if qr_rec.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Revoked QR cannot be extended; reissue a replacement QR instead")

    token_row = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
    now = datetime.now(timezone.utc)
    cur_eff = compute_effective_qr_expiry(order, qr_rec) or now
    new_until = max(now, cur_eff) + timedelta(minutes=int(payload.additional_minutes))
    clean_reason = payload.reason.strip()

    qr_rec.extended_until = new_until
    if order.status == "READY" or qr_rec.expires_at is not None:
        qr_rec.expires_at = new_until
    qr_rec.extension_reason = clean_reason
    qr_rec.extended_by_user_id = staff_user_id
    qr_rec.extension_count = int(qr_rec.extension_count or 0) + 1

    db.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status=order.status,
            to_status=order.status,
            changed_by_user_id=staff_user_id,
            reason=f"Pickup QR extended +{payload.additional_minutes}m: {clean_reason}"[:255],
            metadata_json={
                "event": "pickup_qr_extended",
                "additional_minutes": payload.additional_minutes,
                "extended_until": new_until.isoformat(),
            },
        )
    )
    db.add(
        QRVerificationEvent(
            order_id=order.id,
            pickup_token_id=token_row.id if token_row else None,
            staff_user_id=staff_user_id,
            canteen_id=order.canteen_id,
            counter_id=eff_counter_lock or order.counter_id,
            verification_method="qr_extension",
            presented_code_masked=token_row.token_code if token_row else order.order_number,
            result_code="QR_EXTENDED",
            is_valid=True,
            details=f"Extended +{payload.additional_minutes}m: {clean_reason}"[:255],
        )
    )
    record_audit_log(
        db,
        action="pickup.qr_extended",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=staff_user_id,
        details={
            "pickup_token": token_row.token_code if token_row else None,
            "additional_minutes": payload.additional_minutes,
            "extended_until": new_until.isoformat(),
            "reason": clean_reason,
            "extension_count": qr_rec.extension_count,
        },
    )
    db.commit()
    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "order.qr_extended",
        {"extended_until": new_until.isoformat(), "reason": clean_reason},
    )

    canteen = db.get(Canteen, order.canteen_id)
    counter = db.get(Counter, order.counter_id) if order.counter_id else None
    items_list = [
        {
            "item_name": it.item_name,
            "variant_name": it.variant_name,
            "quantity": it.quantity,
            "special_instructions": it.special_instructions,
            "customizations": [f"{c.option_name}: {c.option_value}" for c in it.customizations],
        }
        for it in order.items
    ]
    is_ready_now = order.status == "READY"
    return PickupVerifyResponse(
        valid=is_ready_now,
        can_handover=is_ready_now,
        verification_status="VALID" if is_ready_now else "NOT_READY",
        result_code="VALID_ORDER" if is_ready_now else "ORDER_NOT_READY",
        message=(
            f"QR extended by +{payload.additional_minutes} min ({clean_reason}). Verified & READY for handover."
            if is_ready_now
            else f"QR extended by +{payload.additional_minutes} min ({clean_reason}). Waiting for kitchen READY status."
        ),
        order_id=order.id,
        order_number=order.order_number,
        pickup_token=token_row.token_code if token_row else None,
        order_status=order.status,
        payment_status=order.payment_status,
        canteen_name=canteen.name if canteen else None,
        counter_id=order.counter_id,
        counter_name=counter.name if counter else None,
        qr_expires_at=new_until,
        qr_extended_until=new_until,
        qr_extension_reason=clean_reason,
        is_kitchen_delayed=bool(order.is_delayed or (order.delayed_minutes or 0) > 0),
        can_extend_qr=False,
        items=items_list,
    )


def confirm_handover(db: Session, payload: HandoverConfirmRequest, staff_user_id: UUID) -> OrderHandoverRecord:
    """
    Atomically confirm food handover.
    Prevents concurrent or duplicate handover using SELECT ... FOR UPDATE, atomic conditional
    status transition (`WHERE status = 'READY'`), and unique DB constraint `uq_handover_order_once`.
    """
    order = db.scalar(select(Order).where(Order.id == payload.order_id).with_for_update())
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if order.payment_status != "CONFIRMED":
        raise HTTPException(status_code=409, detail="Payment not confirmed for this order")

    verified_pay = db.scalar(
        select(Payment).where(Payment.order_id == order.id, Payment.status == "CONFIRMED")
    )
    if not verified_pay:
        raise HTTPException(status_code=409, detail="No verified payment record found for this order")

    existing_ho = db.scalar(select(OrderHandoverRecord).where(OrderHandoverRecord.order_id == order.id))
    if existing_ho or order.status == "COMPLETED":
        token_for_log = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
        _log_verification(
            db,
            order=order,
            token_row=token_for_log,
            staff_user_id=staff_user_id,
            canteen_id=order.canteen_id,
            counter_id=payload.counter_id or order.counter_id,
            method=payload.verification_method,
            presented=token_for_log.token_code if token_for_log else order.order_number,
            result_code="ALREADY_COLLECTED",
            is_valid=False,
            details="Duplicate handover confirmation attempted",
        )
        raise HTTPException(status_code=409, detail="Order has already been collected; duplicate handover rejected")

    if order.status != "READY":
        raise HTTPException(status_code=409, detail=f"Order cannot be handed over while in status {order.status}")

    if payload.counter_id and payload.counter_id != order.counter_id:
        counter = db.get(Counter, order.counter_id)
        raise HTTPException(
            status_code=409,
            detail=f"Wrong counter. Please complete handover at {counter.name if counter else 'assigned counter'}",
        )

    token_row = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id).with_for_update())
    if not token_row:
        raise HTTPException(status_code=409, detail="Pickup token missing for order")

    now = datetime.now(timezone.utc)
    qr_rec = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id).with_for_update())
    if qr_rec and qr_rec.revoked_at is not None:
        raise HTTPException(status_code=409, detail="Pickup QR has been revoked; handover blocked")
    if is_pickup_qr_expired(order, qr_rec, now=now):
        raise HTTPException(
            status_code=409,
            detail="QR validity period has ended. Record an authorized delay extension with a reason before handover.",
        )

    # Atomic conditional state claim guaranteeing at-most-once READY -> COMPLETED across concurrent requests
    claim_res = db.execute(
        update(Order)
        .where(
            Order.id == order.id,
            Order.status == "READY",
            Order.payment_status == "CONFIRMED",
        )
        .values(status="COMPLETED", completed_at=now, updated_at=now)
    )
    if (claim_res.rowcount or 0) != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="Order has already been collected; duplicate handover rejected")

    order.status = "COMPLETED"
    order.completed_at = now
    db.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status="READY",
            to_status="COMPLETED",
            changed_by_user_id=staff_user_id,
            reason="Food handed over at pickup counter",
            metadata_json={"verification_method": payload.verification_method},
        )
    )
    token_row.status = "HANDED_OVER"
    if qr_rec:
        if qr_rec.kitchen_qr_used_at is None:
            qr_rec.kitchen_qr_used_at = now
        if qr_rec.revoked_at is None:
            qr_rec.revoked_at = now

    resv = db.scalar(select(SlotReservation).where(SlotReservation.order_id == order.id))
    if resv and resv.status == "reserved":
        resv.status = "fulfilled"

    handover = OrderHandoverRecord(
        order_id=order.id,
        pickup_token_id=token_row.id,
        counter_id=order.counter_id,
        handed_over_by_user_id=staff_user_id,
        verification_method=payload.verification_method,
        handed_over_at=now,
        notes=payload.notes,
    )
    db.add(handover)
    record_audit_log(
        db,
        action="pickup.handover_confirmed",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=staff_user_id,
        details={"pickup_token": token_row.token_code, "method": payload.verification_method},
    )
    from app.services.event_engine_service import emit_event

    emit_event(
        db,
        event_type="order.completed",
        event_key=f"order.completed:{order.id}",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={
            "order_id": str(order.id),
            "order_number": order.order_number,
            "pickup_token": token_row.token_code,
            "counter_id": str(order.counter_id),
        },
    )
    emit_event(
        db,
        event_type="analytics.updated",
        event_key=f"analytics.updated:completed:{order.id}",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={"order_id": str(order.id), "reason": "order_completed"},
    )
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Order has already been collected") from exc
    db.refresh(handover)
    invalidate_board_and_queue(order.canteen_id)

    try:
        from app.services.notification_service import notify_order_completed
        notify_order_completed(db, order)
        db.commit()
    except ImportError:
        pass

    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "order.completed",
        {"pickup_token": token_row.token_code, "status": "COMPLETED"},
    )
    return handover


def _build_board_item_summaries(db: Session, order_ids: list[UUID]) -> dict[UUID, tuple[str, int]]:
    if not order_ids:
        return {}
    item_rows = db.execute(
        select(OrderItem.order_id, OrderItem.item_name, OrderItem.quantity)
        .where(OrderItem.order_id.in_(order_ids))
        .order_by(OrderItem.id.asc())
    ).all()
    grouped: dict[UUID, list[tuple[str, int]]] = {}
    for oid, name, qty in item_rows:
        grouped.setdefault(oid, []).append((name, int(qty or 1)))
    result: dict[UUID, tuple[str, int]] = {}
    for oid, parts in grouped.items():
        total_qty = sum(q for _, q in parts)
        head = [f"{q}x {n}" for n, q in parts[:3]]
        if len(parts) > 3:
            head.append(f"+{len(parts) - 3} more")
        result[oid] = (", ".join(head), total_qty)
    return result


def get_digital_token_board(
    db: Session,
    canteen_id: Optional[UUID] = None,
    *,
    counter_id: Optional[UUID] = None,
) -> DigitalBoardResponse:
    """Staff-only display board for kitchen/pickup monitors — never exposed without authorization."""
    cache_ns = f"{NS_BOARD}:{canteen_id}" if canteen_id is not None else NS_BOARD
    cache_key = f"digital:{canteen_id or 'all'}:{counter_id or 'all'}"
    hit, cached = cache_manager.get_json(cache_ns, cache_key, l1_ttl=1.0)
    if hit and isinstance(cached, dict):
        return DigitalBoardResponse.model_validate(cached)

    canteen_name = "All Campus Canteens"
    if canteen_id is not None:
        canteen = db.get(Canteen, canteen_id)
        if not canteen or not canteen.is_active:
            raise HTTPException(status_code=404, detail="Canteen not found")
        canteen_name = canteen.name

    today = today_college()
    active_stmt = (
        select(
            PickupToken.token_code,
            PickupToken.sequence_number,
            Counter.name,
            Canteen.id,
            Canteen.name,
            Order.id,
            Order.order_number,
            Order.status,
            Order.ready_at,
            Order.completed_at,
            Order.delayed_minutes,
            Order.created_at,
            Order.updated_at,
        )
        .join(Order, Order.id == PickupToken.order_id)
        .join(Counter, Counter.id == PickupToken.counter_id)
        .join(Canteen, Canteen.id == Order.canteen_id)
        .where(
            Canteen.is_active.is_(True),
            PickupToken.service_date == today,
            Order.status.in_(("PLACED", "ACCEPTED", "PREPARING", "READY")),
        )
        .order_by(Order.is_priority.desc(), PickupToken.sequence_number.asc(), Order.created_at.asc())
        .limit(120)
    )
    completed_stmt = (
        select(
            PickupToken.token_code,
            PickupToken.sequence_number,
            Counter.name,
            Canteen.id,
            Canteen.name,
            Order.id,
            Order.order_number,
            Order.status,
            Order.ready_at,
            Order.completed_at,
            Order.delayed_minutes,
            Order.created_at,
            Order.updated_at,
        )
        .join(Order, Order.id == PickupToken.order_id)
        .join(Counter, Counter.id == PickupToken.counter_id)
        .join(Canteen, Canteen.id == Order.canteen_id)
        .where(
            Canteen.is_active.is_(True),
            PickupToken.service_date == today,
            Order.status == "COMPLETED",
        )
        .order_by(Order.completed_at.desc(), PickupToken.sequence_number.desc())
        .limit(12)
    )
    if canteen_id is not None:
        active_stmt = active_stmt.where(Order.canteen_id == canteen_id)
        completed_stmt = completed_stmt.where(Order.canteen_id == canteen_id)
    if counter_id is not None:
        active_stmt = active_stmt.where(Order.counter_id == counter_id)
        completed_stmt = completed_stmt.where(Order.counter_id == counter_id)

    active_rows = db.execute(active_stmt).all()
    completed_rows = db.execute(completed_stmt).all()

    all_order_ids = [row[5] for row in active_rows] + [row[5] for row in completed_rows]
    summaries = _build_board_item_summaries(db, all_order_ids)

    def _to_item(row: tuple) -> TokenBoardItem:
        tc, seq, cnt_name, cid, cname, oid, onum, st, ra, _ca, dmin, crt, _upd = row
        summary, count = summaries.get(oid, ("", 0))
        return TokenBoardItem(
            token_code=tc,
            counter_name=cnt_name,
            order_status=st,
            ready_at=ra,
            order_id=oid,
            order_number=onum,
            canteen_id=cid,
            canteen_name=cname,
            sequence_number=seq,
            item_summary=summary or None,
            item_count=count,
            delayed_minutes=int(dmin or 0),
            created_at=crt,
        )

    preparing: list[TokenBoardItem] = []
    ready: list[TokenBoardItem] = []
    completed: list[TokenBoardItem] = [_to_item(r) for r in completed_rows]
    for row in active_rows:
        item = _to_item(row)
        if item.order_status in ("PLACED", "ACCEPTED", "PREPARING"):
            preparing.append(item)
        elif item.order_status == "READY":
            ready.append(item)

    fingerprint_parts = [f"{today.isoformat()}|{canteen_id or 'all'}"]
    for row in active_rows + completed_rows:
        upd = row[12].isoformat() if row[12] else ""
        fingerprint_parts.append(f"{row[5]}:{row[7]}:{row[10]}:{upd}:{row[0]}")
    version = sha256_hex("|".join(fingerprint_parts))[:16]

    board_out = DigitalBoardResponse(
        canteen_id=canteen_id,
        canteen_name=canteen_name,
        now_preparing=preparing,
        ready_for_pickup=ready,
        recently_completed=completed,
        updated_at=datetime.now(timezone.utc),
        version=version,
    )
    cache_manager.set_json(cache_ns, cache_key, board_out.model_dump(mode="json"), ttl_seconds=3, l1_ttl=1.0)
    return board_out


def get_public_pickup_board(
    db: Session,
    canteen_id: Optional[UUID] = None,
) -> PublicPickupBoardResponse:
    """
    Public, strictly PII-free cafeteria pickup display for Counter 1 & Counter 2.
    Safe for unauthenticated cafeteria TV screens and CDN Edge caching (ETag + s-maxage).
    Never includes customer name, email, phone, payment details, order number, items, or QR secrets.
    """
    cache_ns = f"{NS_BOARD}:{canteen_id}" if canteen_id is not None else NS_BOARD
    cache_key = f"public_board:{canteen_id or 'all'}"
    hit, cached = cache_manager.get_json(cache_ns, cache_key, l1_ttl=1.5)
    if hit and isinstance(cached, dict):
        return PublicPickupBoardResponse.model_validate(cached)

    canteen_name = "CollegeBites Cafeteria"
    if canteen_id is not None:
        canteen = db.get(Canteen, canteen_id)
        if not canteen or not canteen.is_active:
            raise HTTPException(status_code=404, detail="Canteen not found")
        canteen_name = canteen.name

    counter_stmt = (
        select(Counter.id, Counter.code, Counter.name, Canteen.name)
        .join(Canteen, Canteen.id == Counter.canteen_id)
        .where(Counter.is_active.is_(True), Canteen.is_active.is_(True))
        .order_by(Canteen.name.asc(), Counter.code.asc(), Counter.name.asc())
    )
    if canteen_id is not None:
        counter_stmt = counter_stmt.where(Counter.canteen_id == canteen_id)
    counter_rows = db.execute(counter_stmt).all()

    columns_by_id: dict[UUID, PublicBoardCounterColumn] = {}
    ordered_counter_ids: list[UUID] = []
    for cnt_id, cnt_code, cnt_name, cname in counter_rows:
        ordered_counter_ids.append(cnt_id)
        columns_by_id[cnt_id] = PublicBoardCounterColumn(
            counter_code=cnt_code,
            counter_name=cnt_name,
            canteen_name=cname,
            ready_tokens=[],
            preparing_count=0,
        )

    today = today_college()
    active_stmt = (
        select(
            PickupToken.token_code,
            PickupToken.sequence_number,
            Counter.id,
            Counter.code,
            Counter.name,
            Canteen.name,
            Order.status,
            Order.ready_at,
            Order.completed_at,
            Order.updated_at,
        )
        .join(Order, Order.id == PickupToken.order_id)
        .join(Counter, Counter.id == PickupToken.counter_id)
        .join(Canteen, Canteen.id == Order.canteen_id)
        .where(
            Canteen.is_active.is_(True),
            PickupToken.service_date == today,
            Order.payment_status == "CONFIRMED",
            Order.status.in_(("PLACED", "ACCEPTED", "PREPARING", "READY")),
        )
        .order_by(Order.ready_at.desc(), PickupToken.sequence_number.asc())
        .limit(120)
    )
    collected_stmt = (
        select(
            PickupToken.token_code,
            PickupToken.sequence_number,
            Counter.id,
            Counter.code,
            Counter.name,
            Canteen.name,
            Order.status,
            Order.ready_at,
            Order.completed_at,
            Order.updated_at,
        )
        .join(Order, Order.id == PickupToken.order_id)
        .join(Counter, Counter.id == PickupToken.counter_id)
        .join(Canteen, Canteen.id == Order.canteen_id)
        .where(
            Canteen.is_active.is_(True),
            PickupToken.service_date == today,
            Order.payment_status == "CONFIRMED",
            Order.status == "COMPLETED",
        )
        .order_by(Order.completed_at.desc(), PickupToken.sequence_number.desc())
        .limit(16)
    )
    if canteen_id is not None:
        active_stmt = active_stmt.where(Order.canteen_id == canteen_id)
        collected_stmt = collected_stmt.where(Order.canteen_id == canteen_id)

    active_rows = db.execute(active_stmt).all()
    collected_rows = db.execute(collected_stmt).all()

    ready_flat: list[PublicBoardTokenItem] = []
    preparing_flat: list[PublicBoardTokenItem] = []
    collected_flat: list[PublicBoardTokenItem] = []
    fp_parts = [f"pub|{today.isoformat()}|{canteen_id or 'all'}"]

    for tc, seq, cnt_id, cnt_code, cnt_name, cname, st, ready_at, completed_at, upd in active_rows:
        pub_status = "READY" if st == "READY" else "PREPARING"
        item = PublicBoardTokenItem(
            token_code=tc,
            counter_code=cnt_code,
            counter_name=cnt_name,
            canteen_name=cname,
            status=pub_status,
            sequence_number=int(seq or 0),
            ready_at=ready_at,
            collected_at=None,
        )
        fp_parts.append(f"{tc}:{cnt_code}:{pub_status}:{upd.isoformat() if upd else ''}")
        if pub_status == "READY":
            ready_flat.append(item)
            if cnt_id in columns_by_id:
                columns_by_id[cnt_id].ready_tokens.append(item)
        else:
            preparing_flat.append(item)
            if cnt_id in columns_by_id:
                columns_by_id[cnt_id].preparing_count += 1

    for tc, seq, _cnt_id, cnt_code, cnt_name, cname, _st, ready_at, completed_at, upd in collected_rows:
        item = PublicBoardTokenItem(
            token_code=tc,
            counter_code=cnt_code,
            counter_name=cnt_name,
            canteen_name=cname,
            status="COLLECTED",
            sequence_number=int(seq or 0),
            ready_at=ready_at,
            collected_at=completed_at,
        )
        collected_flat.append(item)
        fp_parts.append(f"{tc}:{cnt_code}:COLLECTED:{upd.isoformat() if upd else ''}")

    version = sha256_hex("|".join(fp_parts))[:16]
    out = PublicPickupBoardResponse(
        canteen_id=canteen_id,
        canteen_name=canteen_name,
        counters=[columns_by_id[cid] for cid in ordered_counter_ids],
        ready_for_pickup=ready_flat,
        now_preparing=preparing_flat,
        recently_collected=collected_flat,
        server_time=datetime.now(timezone.utc),
        version=version,
    )
    cache_manager.set_json(cache_ns, cache_key, out.model_dump(mode="json"), ttl_seconds=3, l1_ttl=1.5)
    return out


def get_operational_token_board(
    db: Session,
    canteen_id: Optional[UUID] = None,
    *,
    counter_id: Optional[UUID] = None,
    include_pickup_qr_path: bool = False,
) -> OperationalTokenBoardResponse:
    """Real-time 5-section operational Token Board for Canteen Managers, Kitchen & Pickup Staff."""
    cache_ns = f"{NS_BOARD}:{canteen_id}" if canteen_id is not None else NS_BOARD
    cache_key = f"ops:{canteen_id or 'all'}:{counter_id or 'all'}:{int(bool(include_pickup_qr_path))}"
    hit, cached = cache_manager.get_json(cache_ns, cache_key, l1_ttl=1.0)
    if hit and isinstance(cached, dict):
        return OperationalTokenBoardResponse.model_validate(cached)

    canteen_name = "All Campus Canteens"
    if canteen_id is not None:
        canteen = db.get(Canteen, canteen_id)
        if not canteen or not canteen.is_active:
            raise HTTPException(status_code=404, detail="Canteen not found")
        canteen_name = canteen.name

    today = today_college()
    base_cols = (
        PickupToken.token_code,
        PickupToken.sequence_number,
        Counter.id,
        Counter.name,
        Canteen.id,
        Canteen.name,
        Order.id,
        Order.order_number,
        Order.status,
        Order.payment_status,
        Order.payment_method,
        Order.total_amount,
        Order.order_type,
        Order.order_channel,
        Order.is_priority,
        Order.delayed_minutes,
        Order.delay_reason,
        Order.estimated_prep_minutes,
        Order.estimated_pickup_at,
        Order.created_at,
        Order.confirmed_at,
        Order.accepted_at,
        Order.preparing_at,
        Order.ready_at,
        Order.completed_at,
        Order.updated_at,
        Order.guest_name,
        Order.customer_id,
        OrderQRCode.token_hash,
        OrderQRCode.verification_path,
    )

    active_stmt = (
        select(*base_cols)
        .join(Order, Order.id == PickupToken.order_id)
        .join(Counter, Counter.id == PickupToken.counter_id)
        .join(Canteen, Canteen.id == Order.canteen_id)
        .outerjoin(OrderQRCode, OrderQRCode.order_id == Order.id)
        .where(
            Canteen.is_active.is_(True),
            PickupToken.service_date == today,
            Order.payment_status == "CONFIRMED",
            Order.status.in_(("PLACED", "ACCEPTED", "PREPARING", "READY")),
        )
        .order_by(Order.is_priority.desc(), PickupToken.sequence_number.asc(), Order.created_at.asc())
        .limit(180)
    )
    completed_stmt = (
        select(*base_cols)
        .join(Order, Order.id == PickupToken.order_id)
        .join(Counter, Counter.id == PickupToken.counter_id)
        .join(Canteen, Canteen.id == Order.canteen_id)
        .outerjoin(OrderQRCode, OrderQRCode.order_id == Order.id)
        .where(
            Canteen.is_active.is_(True),
            PickupToken.service_date == today,
            Order.payment_status == "CONFIRMED",
            Order.status == "COMPLETED",
        )
        .order_by(Order.completed_at.desc(), PickupToken.sequence_number.desc())
        .limit(30)
    )
    if canteen_id is not None:
        active_stmt = active_stmt.where(Order.canteen_id == canteen_id)
        completed_stmt = completed_stmt.where(Order.canteen_id == canteen_id)
    if counter_id is not None:
        active_stmt = active_stmt.where(Order.counter_id == counter_id)
        completed_stmt = completed_stmt.where(Order.counter_id == counter_id)

    active_rows = db.execute(active_stmt).all()
    completed_rows = db.execute(completed_stmt).all()
    all_rows = active_rows + completed_rows

    order_ids = [r[6] for r in all_rows]
    customer_ids = list({r[27] for r in all_rows if r[27] is not None})
    user_names = (
        {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(customer_ids))).all()}
        if customer_ids
        else {}
    )
    items_by_order: dict[UUID, list[TokenBoardOrderItemDetail]] = {}
    if order_ids:
        item_rows = db.scalars(
            select(OrderItem).where(OrderItem.order_id.in_(order_ids)).order_by(OrderItem.id.asc())
        ).all()
        used_station_ids = list({it.station_id for it in item_rows if getattr(it, "station_id", None)})
        stations = (
            {s.id: s.name for s in db.scalars(select(KitchenStation).where(KitchenStation.id.in_(used_station_ids))).all()}
            if used_station_ids
            else {}
        )
        for it in item_rows:
            items_by_order.setdefault(it.order_id, []).append(
                TokenBoardOrderItemDetail(
                    id=it.id,
                    item_name=it.item_name,
                    variant_name=it.variant_name,
                    quantity=it.quantity,
                    prep_status=getattr(it, "prep_status", "PENDING") or "PENDING",
                    station_id=getattr(it, "station_id", None),
                    station_name=stations.get(getattr(it, "station_id", None)),
                    special_instructions=it.special_instructions,
                )
            )

    new_orders: list[OperationalTokenCard] = []
    accepted_orders: list[OperationalTokenCard] = []
    preparing_orders: list[OperationalTokenCard] = []
    ready_orders: list[OperationalTokenCard] = []
    completed_orders: list[OperationalTokenCard] = []

    fp_parts = [f"ops|{today.isoformat()}|{canteen_id or 'all'}"]
    for r in all_rows:
        (
            tc, seq, cnt_id, cnt_name, cid, cname, oid, onum, st, pst, pmethod,
            tot_amt, otype, ochan, is_prio, dmin, dreason, est_mins, est_at,
            crt, cnf, acc, prp, rdy, cmp, upd, gname, cust_id, qr_hash, qr_path
        ) = r
        cust_label = user_names.get(cust_id) or (gname.strip() if gname else None) or "Walk-in / Guest"
        card_items = items_by_order.get(oid, [])
        qr_ref = f"QR-{qr_hash[:8].upper()}" if qr_hash else f"TKN-{tc}"
        card = OperationalTokenCard(
            order_id=oid,
            order_number=onum,
            token_code=tc,
            sequence_number=seq,
            qr_reference=qr_ref,
            qr_verification_path=qr_path if include_pickup_qr_path else None,
            canteen_id=cid,
            canteen_name=cname,
            counter_id=cnt_id,
            counter_name=cnt_name,
            customer_label=cust_label,
            order_type=otype,
            order_channel=ochan,
            status=st,
            payment_status=pst,
            payment_method=pmethod,
            total_amount=tot_amt,
            is_priority=bool(is_prio),
            delayed_minutes=int(dmin or 0),
            delay_reason=dreason,
            estimated_prep_minutes=int(est_mins or 12),
            estimated_pickup_at=est_at,
            created_at=crt,
            confirmed_at=cnf,
            accepted_at=acc,
            preparing_at=prp,
            ready_at=rdy,
            completed_at=cmp,
            items=card_items,
        )
        item_fp = ",".join(f"{i.id}:{i.prep_status}" for i in card_items)
        fp_parts.append(f"{oid}:{st}:{bool(is_prio)}:{dmin}:{upd.isoformat() if upd else ''}:{item_fp}")

        if st == "PLACED":
            new_orders.append(card)
        elif st == "ACCEPTED":
            accepted_orders.append(card)
        elif st == "PREPARING":
            preparing_orders.append(card)
        elif st == "READY":
            ready_orders.append(card)
        elif st == "COMPLETED":
            completed_orders.append(card)

    version = sha256_hex("|".join(fp_parts))[:16]
    ops_out = OperationalTokenBoardResponse(
        canteen_id=canteen_id,
        canteen_name=canteen_name,
        new_orders=new_orders,
        accepted_orders=accepted_orders,
        preparing_orders=preparing_orders,
        ready_for_pickup=ready_orders,
        completed_orders=completed_orders,
        counts={
            "new_orders": len(new_orders),
            "accepted_orders": len(accepted_orders),
            "preparing_orders": len(preparing_orders),
            "ready_for_pickup": len(ready_orders),
            "completed_orders": len(completed_orders),
        },
        updated_at=datetime.now(timezone.utc),
        version=version,
    )
    cache_manager.set_json(cache_ns, cache_key, ops_out.model_dump(mode="json"), ttl_seconds=3, l1_ttl=1.0)
    return ops_out
