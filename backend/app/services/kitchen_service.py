from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.cache import NS_QUEUE, cache_manager, invalidate_board_and_queue
from app.core.security import sha256_hex, verify_signed_kitchen_qr_token_format, verify_signed_qr_token_format
from app.core.time_utils import now_college
from app.models.auth import StaffProfile, User
from app.models.college import Canteen, Counter, Kitchen, KitchenStation
from app.models.engagement import Notification
from app.models.inventory import InventoryItem, StockBatch, StockMovement
from app.models.menu import FoodItem, Ingredient
from app.models.order import Order, OrderAssignment, OrderItem, OrderStatusHistory
from app.models.payment import OrderQRCode, PickupToken, QRVerificationEvent
from app.schemas.operations import DelayReportRequest, ItemUnavailableRequest
from app.schemas.order import OrderOut
from app.services import security_service
from app.services.audit_service import record_audit_log
from app.services.inventory_service import refresh_food_item_ingredient_sufficiency
from app.services.notification_service import notify_customer_order_event
from app.services.order_service import cancel_or_reject_order, serialize_order, serialize_orders_batch, transition_order_status
from app.websockets import emit_order_event_sync, emit_user_notification_sync, ws_manager

KITCHEN_ACTIVE_STATUSES = ("PLACED", "ACCEPTED", "PREPARING", "READY")


def _current_service_window_start_utc() -> datetime:
    """Start of the current college service day (minus 4h midnight buffer) in UTC."""
    local_now = now_college()
    day_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(hours=4)
    return day_start.astimezone(timezone.utc)


def list_kitchen_orders(
    db: Session,
    canteen_id: Optional[UUID] = None,
    status_filter: Optional[str] = None,
    kitchen_id: Optional[UUID] = None,
    station_id: Optional[UUID] = None,
    include_stale: bool = False,
    limit: int = 100,
    offset: int = 0,
) -> list[OrderOut]:
    bounded_limit = max(1, min(int(limit or 100), 300))
    bounded_offset = max(0, int(offset or 0))
    cache_ns = f"{NS_QUEUE}:{canteen_id}" if canteen_id else NS_QUEUE
    cache_key = (
        f"korders:{canteen_id or 'all'}:{status_filter or 'active'}:{kitchen_id or 'all'}:"
        f"{station_id or 'all'}:{int(bool(include_stale))}:{bounded_offset}:{bounded_limit}"
    )
    hit, cached = cache_manager.get_json(cache_ns, cache_key, l1_ttl=1.5)
    if hit and isinstance(cached, list):
        return [OrderOut.model_validate(x) for x in cached]

    stmt = (
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.payment_status == "CONFIRMED")
        .order_by(Order.is_delayed.desc(), Order.is_priority.desc(), Order.confirmed_at.asc(), Order.created_at.asc())
    )
    if canteen_id is not None:
        stmt = stmt.where(Order.canteen_id == canteen_id)
    if not include_stale:
        stmt = stmt.where(Order.created_at >= _current_service_window_start_utc())
    if kitchen_id:
        stmt = stmt.where(Order.kitchen_id == kitchen_id)
    if station_id:
        stmt = stmt.where(Order.id.in_(select(OrderItem.order_id).where(OrderItem.station_id == station_id)))
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    else:
        stmt = stmt.where(Order.status.in_(KITCHEN_ACTIVE_STATUSES))
    stmt = stmt.offset(bounded_offset).limit(bounded_limit)
    orders = db.scalars(stmt).all()
    result = serialize_orders_batch(db, list(orders), include_kitchen_qr=True)
    cache_manager.set_json(cache_ns, cache_key, [r.model_dump(mode="json") for r in result], ttl_seconds=3, l1_ttl=1.5)
    return result


def _extract_kitchen_qr_token(raw_payload: str) -> str:
    txt = (raw_payload or "").strip()
    if "#kitchen_token=" in txt:
        return txt.split("#kitchen_token=", 1)[1].split("&", 1)[0].strip()
    if "#token=" in txt:
        return txt.split("#token=", 1)[1].split("&", 1)[0].strip()
    if "token=" in txt:
        return txt.split("token=", 1)[1].split("&", 1)[0].strip()
    return txt


def scan_kitchen_qr_mark_ready(
    db: Session,
    *,
    qr_payload: str,
    staff_user_id: UUID,
    scoped_canteen_id: Optional[UUID] = None,
) -> dict:
    """
    Validate a separate Kitchen completion QR (CBK.<raw>.<hmac>) and transition an active
    paid order directly to READY exactly once. Never expires due to the 30-minute prep timer.
    """
    raw_token = _extract_kitchen_qr_token(qr_payload)
    masked = (raw_token[:12] + "...") if raw_token and len(raw_token) > 12 else raw_token

    def _log_scan(
        *,
        order: Optional[Order],
        token_row: Optional[PickupToken],
        result_code: str,
        is_valid: bool,
        details: str,
    ) -> None:
        db.add(
            QRVerificationEvent(
                order_id=order.id if order else None,
                pickup_token_id=token_row.id if token_row else None,
                staff_user_id=staff_user_id,
                canteen_id=order.canteen_id if order else scoped_canteen_id,
                counter_id=order.counter_id if order else None,
                verification_method="kitchen_qr_scan",
                presented_code_masked=masked,
                result_code=result_code,
                is_valid=is_valid,
                details=details,
            )
        )
        if not is_valid and result_code == "INVALID_KITCHEN_QR":
            security_service.record_qr_fraud_if_applicable(
                db,
                order=order,
                canteen_id=order.canteen_id if order else scoped_canteen_id,
                staff_user_id=staff_user_id,
                method="qr_scan",
                presented=raw_token,
                result_code="INVALID_QR",
            )

    if verify_signed_qr_token_format(raw_token):
        _log_scan(
            order=None,
            token_row=None,
            result_code="WRONG_QR_TYPE",
            is_valid=False,
            details="Customer pickup QR scanned at kitchen station instead of Kitchen QR",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": False,
            "result_code": "WRONG_QR_TYPE",
            "message": "This is a Customer Pickup QR. Scan the Kitchen QR (CBK) to confirm food is READY.",
            "order": None,
        }

    if not verify_signed_kitchen_qr_token_format(raw_token):
        _log_scan(
            order=None,
            token_row=None,
            result_code="INVALID_KITCHEN_QR",
            is_valid=False,
            details="Kitchen QR cryptographic signature failed",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": False,
            "result_code": "INVALID_KITCHEN_QR",
            "message": "Invalid or tampered Kitchen QR credential.",
            "order": None,
        }

    token_hash = sha256_hex(raw_token)
    qr_rec = db.scalar(
        select(OrderQRCode).where(OrderQRCode.kitchen_qr_token_hash == token_hash).with_for_update()
    )
    if not qr_rec:
        _log_scan(
            order=None,
            token_row=None,
            result_code="INVALID_KITCHEN_QR",
            is_valid=False,
            details="Kitchen QR hash not found",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": False,
            "result_code": "INVALID_KITCHEN_QR",
            "message": "Kitchen QR credential not recognized.",
            "order": None,
        }

    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == qr_rec.order_id)
        .with_for_update()
    )
    token_row = db.get(PickupToken, qr_rec.pickup_token_id) if qr_rec.pickup_token_id else None
    if not order:
        _log_scan(
            order=None,
            token_row=token_row,
            result_code="ORDER_NOT_FOUND",
            is_valid=False,
            details="Order missing for Kitchen QR",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": False,
            "result_code": "ORDER_NOT_FOUND",
            "message": "Order not found.",
            "order": None,
        }

    if scoped_canteen_id and order.canteen_id != scoped_canteen_id:
        _log_scan(
            order=order,
            token_row=token_row,
            result_code="WRONG_CANTEEN",
            is_valid=False,
            details="Staff user not authorized for this order's canteen",
        )
        db.commit()
        raise HTTPException(status_code=403, detail="Staff user is not authorized for this canteen")

    if order.status == "COMPLETED":
        _log_scan(
            order=order,
            token_row=token_row,
            result_code="ALREADY_COLLECTED",
            is_valid=False,
            details="Order already collected; Kitchen QR permanently invalidated",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": True,
            "result_code": "ALREADY_COLLECTED",
            "message": f"Order {order.order_number} has already been collected.",
            "order": serialize_order(db, order, include_kitchen_qr=True, evaluate_sla=False),
        }

    if qr_rec.revoked_at is not None or order.status in ("CANCELLED", "REJECTED"):
        _log_scan(
            order=order,
            token_row=token_row,
            result_code="CANCELLED_OR_REVOKED",
            is_valid=False,
            details=f"Order is {order.status}; Kitchen QR revoked",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": False,
            "result_code": "CANCELLED_OR_REVOKED",
            "message": f"Order {order.order_number} was {order.status.lower()}; Kitchen QR is invalid.",
            "order": serialize_order(db, order, include_kitchen_qr=True, evaluate_sla=False),
        }

    if order.payment_status != "CONFIRMED":
        _log_scan(
            order=order,
            token_row=token_row,
            result_code="PAYMENT_NOT_CONFIRMED",
            is_valid=False,
            details="Unpaid order cannot be marked READY",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": False,
            "result_code": "PAYMENT_NOT_CONFIRMED",
            "message": "Order payment is not confirmed.",
            "order": serialize_order(db, order, include_kitchen_qr=True, evaluate_sla=False),
        }

    if order.status == "READY" or qr_rec.kitchen_qr_used_at is not None:
        _log_scan(
            order=order,
            token_row=token_row,
            result_code="ALREADY_READY",
            is_valid=False,
            details="Duplicate Kitchen QR scan ignored (order already READY)",
        )
        db.commit()
        return {
            "valid": False,
            "already_ready": True,
            "result_code": "ALREADY_READY",
            "message": f"Token {token_row.token_code if token_row else order.order_number} is already READY. Duplicate scan ignored.",
            "order": serialize_order(db, order, include_kitchen_qr=True, evaluate_sla=False),
        }

    # Valid Kitchen QR scan -> transition directly to READY (works even if DELAYED past 30m!)
    now = datetime.now(timezone.utc)
    for item in order.items:
        item.prep_status = "READY"
    transition_order_status(
        db,
        order,
        "READY",
        actor_user_id=staff_user_id,
        reason="Kitchen QR scanned — food prepared and READY for pickup",
        metadata={
            "event": "kitchen_qr_ready",
            "was_delayed": bool(order.is_delayed),
            "scanner_user_id": str(staff_user_id),
        },
    )
    qr_rec.kitchen_qr_used_at = now
    qr_rec.kitchen_qr_scanned_by_user_id = staff_user_id

    from app.services.token_service import sync_qr_validity_on_order_ready

    sync_qr_validity_on_order_ready(db, order, actor_user_id=staff_user_id, now=now)

    _log_scan(
        order=order,
        token_row=token_row,
        result_code="MARKED_READY",
        is_valid=True,
        details="Kitchen QR validated; order marked READY for pickup",
    )

    try:
        from app.services.notification_service import notify_order_ready

        notify_order_ready(db, order)
    except Exception:
        pass

    try:
        from app.services.queue_service import finalize_queue_estimate_for_order

        finalize_queue_estimate_for_order(db, order)
    except Exception:
        pass

    record_audit_log(
        db,
        action="kitchen.qr_ready",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=staff_user_id,
        details={
            "pickup_token": token_row.token_code if token_row else None,
            "was_delayed": bool(order.is_delayed),
        },
    )
    from app.services.event_engine_service import emit_event

    emit_event(
        db,
        event_type="pickup.ready",
        event_key=f"pickup.ready:{order.id}",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={
            "order_id": str(order.id),
            "order_number": order.order_number,
            "pickup_token": token_row.token_code if token_row else None,
            "source": "kitchen_qr",
        },
    )
    emit_event(
        db,
        event_type="analytics.updated",
        event_key=f"analytics.updated:ready:{order.id}",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={"order_id": str(order.id), "reason": "order_ready"},
    )
    db.commit()
    invalidate_board_and_queue(order.canteen_id)
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "order.ready",
        {
            "status": "READY",
            "pickup_token": token_row.token_code if token_row else None,
            "counter_id": str(order.counter_id),
        },
    )
    cnt = db.get(Counter, order.counter_id)
    t_code = token_row.token_code if token_row else order.order_number
    return {
        "valid": True,
        "already_ready": False,
        "result_code": "MARKED_READY",
        "message": f"Token {t_code} is now READY at {cnt.name if cnt else 'pickup counter'}!",
        "order": serialize_order(db, loaded, include_kitchen_qr=True, evaluate_sla=False),
    }


def list_grouped_kitchen_items(
    db: Session,
    canteen_id: UUID,
    *,
    status_filter: Optional[str] = None,
    kitchen_id: Optional[UUID] = None,
    station_id: Optional[UUID] = None,
    include_stale: bool = False,
) -> list[dict]:
    """Item-grouped KDS view aggregating live confirmed active orders by FoodItem (zero duplicate order tables)."""
    stmt = (
        select(Order)
        .options(selectinload(Order.items))
        .where(Order.canteen_id == canteen_id, Order.payment_status == "CONFIRMED")
        .order_by(Order.is_priority.desc(), Order.created_at.asc())
    )
    if not include_stale:
        stmt = stmt.where(Order.created_at >= _current_service_window_start_utc())
    if kitchen_id:
        stmt = stmt.where(Order.kitchen_id == kitchen_id)
    if status_filter:
        stmt = stmt.where(Order.status == status_filter)
    else:
        stmt = stmt.where(Order.status.in_(("PLACED", "ACCEPTED", "PREPARING")))
    orders = db.scalars(stmt).all()
    grouped: dict[str, dict] = {}
    for o in orders:
        for oi in o.items:
            if station_id and oi.station_id != station_id:
                continue
            key = f"{oi.food_item_id or oi.item_name}:{oi.variant_name or ''}"
            entry = grouped.get(key)
            if not entry:
                entry = {
                    "food_item_id": str(oi.food_item_id) if oi.food_item_id else None,
                    "item_name": oi.item_name,
                    "variant_name": oi.variant_name,
                    "total_quantity": 0,
                    "pending_quantity": 0,
                    "preparing_quantity": 0,
                    "ready_quantity": 0,
                    "priority_order_count": 0,
                    "orders": [],
                }
                grouped[key] = entry
            qty = int(oi.quantity or 0)
            entry["total_quantity"] += qty
            p_st = (oi.prep_status or "PENDING").upper()
            if p_st == "READY":
                entry["ready_quantity"] += qty
            elif p_st == "PREPARING":
                entry["preparing_quantity"] += qty
            else:
                entry["pending_quantity"] += qty
            if o.is_priority:
                entry["priority_order_count"] += 1
            entry["orders"].append(
                {
                    "order_id": str(o.id),
                    "order_number": o.order_number,
                    "order_status": o.status,
                    "quantity": qty,
                    "prep_status": p_st,
                    "is_priority": bool(o.is_priority),
                }
            )
    return sorted(grouped.values(), key=lambda x: (-x["priority_order_count"], -x["total_quantity"], x["item_name"]))


def accept_order(db: Session, order_id: UUID, staff_user_id: UUID) -> OrderOut:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.payment_status != "CONFIRMED":
        raise HTTPException(status_code=409, detail="Order cannot be accepted before payment verification")
    transition_order_status(db, order, "ACCEPTED", actor_user_id=staff_user_id, reason="Accepted by kitchen")
    from app.services.receipt_service import ensure_kot_print_job_for_accepted_order

    ensure_kot_print_job_for_accepted_order(db, order, actor_user_id=staff_user_id)
    notify_customer_order_event(
        db,
        order,
        event_type="order_accepted",
        title="Order Accepted by Kitchen",
        message=f"Your order {order.order_number} has been accepted and queued for preparation.",
    )
    record_audit_log(db, action="kitchen.order_accepted", entity_type="order", entity_id=order.order_number, actor_user_id=staff_user_id)
    from app.services.event_engine_service import emit_event

    emit_event(
        db,
        event_type="order.prep_updated",
        event_key=f"order.prep_updated:{order.id}:ACCEPTED",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={"order_id": str(order.id), "order_number": order.order_number, "stage": "ACCEPTED"},
    )
    db.commit()
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    emit_order_event_sync(str(order.canteen_id), str(order.id), "order.accepted", {"status": "ACCEPTED"})
    return serialize_order(db, loaded)


def start_preparing_order(db: Session, order_id: UUID, staff_user_id: UUID) -> OrderOut:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    transition_order_status(db, order, "PREPARING", actor_user_id=staff_user_id, reason="Kitchen started preparation")
    notify_customer_order_event(
        db,
        order,
        event_type="order_preparing",
        title="Preparation Started",
        message=f"Chefs started preparing your order {order.order_number}.",
    )
    record_audit_log(db, action="kitchen.order_preparing", entity_type="order", entity_id=order.order_number, actor_user_id=staff_user_id)
    from app.services.event_engine_service import emit_event

    emit_event(
        db,
        event_type="order.prep_updated",
        event_key=f"order.prep_updated:{order.id}:PREPARING",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={"order_id": str(order.id), "order_number": order.order_number, "stage": "PREPARING"},
    )
    db.commit()
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    emit_order_event_sync(str(order.canteen_id), str(order.id), "order.preparing", {"status": "PREPARING"})
    return serialize_order(db, loaded)


def mark_order_ready(db: Session, order_id: UUID, staff_user_id: UUID) -> OrderOut:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    transition_order_status(db, order, "READY", actor_user_id=staff_user_id, reason="Order ready for pickup")

    from app.services.token_service import sync_qr_validity_on_order_ready

    sync_qr_validity_on_order_ready(db, order, actor_user_id=staff_user_id)

    try:
        from app.services.notification_service import notify_order_ready
        notify_order_ready(db, order)
    except ImportError:
        pass

    try:
        from app.services.queue_service import finalize_queue_estimate_for_order
        finalize_queue_estimate_for_order(db, order)
    except Exception as exc:
        import logging

        logging.getLogger(__name__).warning("Queue estimate finalization failed for order %s: %s", order.order_number, exc)

    record_audit_log(db, action="kitchen.order_ready", entity_type="order", entity_id=order.order_number, actor_user_id=staff_user_id)
    from app.services.event_engine_service import emit_event

    emit_event(
        db,
        event_type="pickup.ready",
        event_key=f"pickup.ready:{order.id}",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={"order_id": str(order.id), "order_number": order.order_number, "source": "kitchen_manual"},
    )
    emit_event(
        db,
        event_type="analytics.updated",
        event_key=f"analytics.updated:ready:{order.id}",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={"order_id": str(order.id), "reason": "order_ready"},
    )
    db.commit()
    invalidate_board_and_queue(order.canteen_id)
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    emit_order_event_sync(str(order.canteen_id), str(order.id), "order.ready", {"status": "READY"})
    return serialize_order(db, loaded)


def report_order_delay(db: Session, order_id: UUID, payload: DelayReportRequest, staff_user_id: UUID) -> OrderOut:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.payment_status != "CONFIRMED" or order.status not in KITCHEN_ACTIVE_STATUSES:
        raise HTTPException(status_code=409, detail=f"Cannot delay order in status {order.status}")
    prev_status = order.status
    order.delayed_minutes += payload.additional_minutes
    order.delay_reason = payload.reason
    base_pickup = order.estimated_pickup_at or datetime.now(timezone.utc)
    order.estimated_pickup_at = base_pickup + timedelta(minutes=payload.additional_minutes)

    from app.services.token_service import record_kitchen_delay_qr_extension

    record_kitchen_delay_qr_extension(
        db,
        order,
        additional_minutes=payload.additional_minutes,
        reason=payload.reason,
        actor_user_id=staff_user_id,
    )
    db.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status=prev_status,
            to_status=prev_status,
            changed_by_user_id=staff_user_id,
            reason=f"Delayed +{payload.additional_minutes}m: {payload.reason}",
        )
    )
    notify_customer_order_event(
        db,
        order,
        event_type="order_delayed",
        title=f"Order Delayed +{payload.additional_minutes} min",
        message=f"Order {order.order_number} delayed by {payload.additional_minutes} mins ({payload.reason}).",
        priority="high",
        send_external=True,
        dedup_suffix=str(order.delayed_minutes),
    )
    record_audit_log(
        db,
        action="kitchen.order_delayed",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=staff_user_id,
        details={"additional_minutes": payload.additional_minutes, "reason": payload.reason},
    )
    from app.services.event_engine_service import emit_event

    emit_event(
        db,
        event_type="order.prep_updated",
        event_key=f"order.prep_updated:{order.id}:DELAYED:{order.delayed_minutes}",
        aggregate_type="order",
        aggregate_id=str(order.id),
        canteen_id=order.canteen_id,
        correlation_id=f"order:{order.id}",
        payload={
            "order_id": str(order.id),
            "order_number": order.order_number,
            "stage": "DELAYED",
            "delayed_minutes": order.delayed_minutes,
        },
    )
    db.commit()
    invalidate_board_and_queue(order.canteen_id)
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "order.delayed",
        {"delayed_minutes": order.delayed_minutes, "reason": payload.reason},
    )
    return serialize_order(db, loaded)


def toggle_order_priority(db: Session, order_id: UUID, is_priority: bool, staff_user_id: UUID) -> OrderOut:
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status not in KITCHEN_ACTIVE_STATUSES:
        raise HTTPException(status_code=409, detail=f"Cannot change priority in status {order.status}")
    order.is_priority = is_priority
    record_audit_log(
        db,
        action="kitchen.order_priority_updated",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=staff_user_id,
        details={"is_priority": is_priority},
    )
    db.commit()
    invalidate_board_and_queue(order.canteen_id)
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "order.priority_updated",
        {"is_priority": is_priority},
    )
    return serialize_order(db, loaded)


def update_order_item_prep_status(
    db: Session, order_item_id: UUID, prep_status: str, staff_user_id: UUID
) -> OrderOut:
    item = db.scalar(select(OrderItem).where(OrderItem.id == order_item_id).with_for_update())
    if not item:
        raise HTTPException(status_code=404, detail="Order item not found")
    order = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == item.order_id)
        .with_for_update()
    )
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.status not in ("ACCEPTED", "PREPARING", "PLACED"):
        raise HTTPException(status_code=409, detail=f"Cannot update item prep status when order is {order.status}")
    item.prep_status = prep_status
    record_audit_log(
        db,
        action="kitchen.order_item_prep_status",
        entity_type="order_item",
        entity_id=str(item.id),
        actor_user_id=staff_user_id,
        details={"order_number": order.order_number, "item_name": item.item_name, "prep_status": prep_status},
    )
    db.commit()
    db.expire_all()
    loaded = db.scalar(
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.id == order.id)
    )
    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "order.item_updated",
        {"order_item_id": str(item.id), "prep_status": prep_status},
    )
    return serialize_order(db, loaded)


def toggle_item_availability_from_kitchen(
    db: Session, food_item_id: UUID, payload: ItemUnavailableRequest, staff_user_id: UUID
) -> dict:
    item = db.get(FoodItem, food_item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Food item not found")
    item.is_available = payload.is_available
    if not payload.is_available:
        from app.services.notification_service import create_role_notifications

        create_role_notifications(
            db,
            roles=["inventory_manager", "canteen_manager"],
            canteen_id=item.canteen_id,
            event_type="item_unavailable",
            category="inventory",
            priority="high",
            title=f"Item Marked Unavailable • {item.name}",
            message=f"Kitchen disabled {item.name}: {payload.reason}",
            event_id_base=f"item_unavail:{item.id}:{int(datetime.now(timezone.utc).timestamp() // 60)}",
        )
    record_audit_log(
        db,
        action="kitchen.item_availability_changed",
        entity_type="food_item",
        entity_id=str(item.id),
        actor_user_id=staff_user_id,
        details={"name": item.name, "is_available": payload.is_available, "reason": payload.reason},
    )
    db.commit()
    from app.core.cache import invalidate_menu

    invalidate_menu(item.canteen_id)
    ws_manager.schedule_broadcast(
        f"board:{item.canteen_id}",
        {"event": "menu.availability_changed", "canteen_id": str(item.canteen_id), "data": {"food_item_id": str(item.id), "is_available": item.is_available}},
    )
    ws_manager.schedule_broadcast(
        f"kitchen:{item.canteen_id}",
        {"event": "menu.availability_changed", "canteen_id": str(item.canteen_id), "data": {"food_item_id": str(item.id), "is_available": item.is_available}},
    )
    return {"id": str(item.id), "name": item.name, "is_available": item.is_available}


def reject_order_from_kitchen(db: Session, order_id: UUID, reason: str, staff_user_id: UUID) -> OrderOut:
    """Reject an order from kitchen before handover; paid orders trigger automatic exception refund (wallet credit for users, original method or flagged for staff for guests)."""
    out = cancel_or_reject_order(
        db,
        order_id,
        cancellation_type="rejected",
        reason=reason,
        actor_user_id=staff_user_id,
        is_staff=True,
    )
    order = db.get(Order, order_id)
    if order:
        refund_note = (
            "Full amount has been credited to your wallet."
            if order.customer_id is not None and order.payment_status == "CONFIRMED"
            else (
                "A refund to your original payment method has been initiated (or flagged for staff review if unavailable)."
                if order.payment_status == "CONFIRMED"
                else "No payment was captured."
            )
        )
        notify_customer_order_event(
            db,
            order,
            event_type="order_rejected",
            title=f"Order {order.order_number} Rejected",
            message=f"Rejected by kitchen ({reason}). {refund_note}",
            priority="high",
            send_external=True,
        )
        db.commit()
    return out


def list_canteen_ingredients_for_kitchen(db: Session, canteen_id: UUID) -> list[dict]:
    rows = db.execute(
        select(InventoryItem, Ingredient)
        .join(Ingredient, Ingredient.id == InventoryItem.ingredient_id)
        .where(InventoryItem.canteen_id == canteen_id, InventoryItem.is_archived.is_(False))
        .order_by(Ingredient.name)
    ).all()
    return [
        {
            "inventory_item_id": str(inv.id),
            "ingredient_id": str(ing.id),
            "name": ing.name,
            "sku": ing.sku,
            "unit": inv.unit,
            "current_quantity": str(inv.current_quantity),
            "reorder_level": str(inv.reorder_level),
            "is_available": inv.is_available,
        }
        for inv, ing in rows
    ]


def report_ingredient_unavailable(db: Session, inventory_item_id: UUID, reason: str, staff_user_id: UUID) -> dict:
    inv = db.scalar(select(InventoryItem).where(InventoryItem.id == inventory_item_id).with_for_update())
    if not inv:
        raise HTTPException(status_code=404, detail="Inventory item not found")
    ing = db.get(Ingredient, inv.ingredient_id)
    prev_qty = inv.current_quantity
    delta = -prev_qty if prev_qty > 0 else Decimal("0.000")
    inv.current_quantity = Decimal("0.000")
    inv.is_available = False
    batches = db.scalars(
        select(StockBatch)
        .where(StockBatch.inventory_item_id == inv.id, StockBatch.remaining_quantity > 0)
        .with_for_update()
    ).all()
    for batch in batches:
        batch.remaining_quantity = Decimal("0.000")
    if delta != 0:
        db.add(
            StockMovement(
                inventory_item_id=inv.id,
                movement_type="kitchen_depleted",
                quantity_delta=delta,
                balance_after=inv.current_quantity,
                reference_type="kitchen_report",
                reference_id=str(inv.id),
                created_by_user_id=staff_user_id,
                notes=reason,
            )
        )
    blocked = refresh_food_item_ingredient_sufficiency(db, inv.canteen_id)
    from app.services.notification_service import create_role_notifications

    create_role_notifications(
        db,
        roles=["inventory_manager", "canteen_manager"],
        canteen_id=inv.canteen_id,
        event_type="ingredient_unavailable",
        category="inventory",
        priority="critical",
        title=f"Kitchen Ingredient Out of Stock • {ing.name if ing else inv.id}",
        message=f"Reported unavailable by kitchen: {reason}. Blocked dishes: {', '.join(blocked) or 'None'}",
        event_id_base=f"ing_unavail:{inv.id}:{int(datetime.now(timezone.utc).timestamp() // 60)}",
    )
    record_audit_log(
        db,
        action="kitchen.ingredient_unavailable",
        entity_type="inventory_item",
        entity_id=str(inv.id),
        actor_user_id=staff_user_id,
        details={"ingredient": ing.name if ing else None, "reason": reason, "blocked_items": blocked},
    )
    db.commit()
    from app.core.cache import invalidate_menu

    invalidate_menu(inv.canteen_id)
    ws_manager.schedule_broadcast(
        f"board:{inv.canteen_id}",
        {"event": "menu.availability_changed", "canteen_id": str(inv.canteen_id), "data": {"blocked_food_items": blocked}},
    )
    ws_manager.schedule_broadcast(
        f"kitchen:{inv.canteen_id}",
        {"event": "menu.availability_changed", "canteen_id": str(inv.canteen_id), "data": {"blocked_food_items": blocked}},
    )
    return {
        "inventory_item_id": str(inv.id),
        "ingredient_name": ing.name if ing else "",
        "current_quantity": "0.000",
        "is_available": inv.is_available,
        "blocked_food_items": blocked,
    }


def restore_ingredient_availability(db: Session, inventory_item_id: UUID, staff_user_id: UUID) -> dict:
    inv = db.scalar(select(InventoryItem).where(InventoryItem.id == inventory_item_id).with_for_update())
    if not inv:
        raise HTTPException(status_code=404, detail="Inventory item not found")
    ing = db.get(Ingredient, inv.ingredient_id)
    inv.is_available = True
    blocked = refresh_food_item_ingredient_sufficiency(db, inv.canteen_id)
    record_audit_log(
        db,
        action="kitchen.ingredient_restored",
        entity_type="inventory_item",
        entity_id=str(inv.id),
        actor_user_id=staff_user_id,
        details={"ingredient": ing.name if ing else None, "blocked_items": blocked},
    )
    db.commit()
    from app.core.cache import invalidate_menu

    invalidate_menu(inv.canteen_id)
    ws_manager.schedule_broadcast(
        f"kitchen:{inv.canteen_id}",
        {"event": "menu.availability_changed", "canteen_id": str(inv.canteen_id), "data": {"blocked_food_items": blocked}},
    )
    return {
        "inventory_item_id": str(inv.id),
        "ingredient_name": ing.name if ing else "",
        "current_quantity": str(inv.current_quantity),
        "is_available": inv.is_available,
        "blocked_food_items": blocked,
    }


def list_canteen_stations_with_workload(db: Session, canteen_id: UUID) -> list[dict]:
    rows = db.execute(
        select(KitchenStation, Kitchen.name)
        .join(Kitchen, Kitchen.id == KitchenStation.kitchen_id)
        .where(Kitchen.canteen_id == canteen_id, KitchenStation.is_active.is_(True))
        .order_by(Kitchen.name, KitchenStation.name)
    ).all()
    if not rows:
        return []
    station_ids = [st.id for st, _ in rows]
    workload_rows = db.execute(
        select(OrderItem.station_id, func.count(OrderItem.id), func.coalesce(func.sum(OrderItem.quantity), 0))
        .join(Order, Order.id == OrderItem.order_id)
        .where(
            OrderItem.station_id.in_(station_ids),
            Order.canteen_id == canteen_id,
            Order.status.in_(("PLACED", "ACCEPTED", "PREPARING")),
            OrderItem.prep_status != "READY",
        )
        .group_by(OrderItem.station_id)
    ).all()
    wl_map = {sid: (int(line_cnt), int(qty_sum)) for sid, line_cnt, qty_sum in workload_rows}
    return [
        {
            "id": str(st.id),
            "kitchen_id": str(st.kitchen_id),
            "kitchen_name": k_name,
            "name": st.name,
            "station_type": st.station_type,
            "is_active": st.is_active,
            "pending_lines": wl_map.get(st.id, (0, 0))[0],
            "pending_units": wl_map.get(st.id, (0, 0))[1],
        }
        for st, k_name in rows
    ]


def list_canteen_kitchen_staff(db: Session, canteen_id: UUID) -> list[dict]:
    rows = db.execute(
        select(User, StaffProfile)
        .join(StaffProfile, StaffProfile.user_id == User.id)
        .where(
            User.is_active.is_(True),
            StaffProfile.assigned_canteen_id == canteen_id,
        )
        .order_by(User.full_name.asc())
    ).all()
    return [
        {
            "user_id": str(u.id),
            "full_name": u.full_name,
            "employee_code": sp.employee_code,
            "designation": sp.designation,
            "is_on_duty": sp.is_on_duty,
        }
        for u, sp in rows
    ]


def assign_order_to_station_or_staff(
    db: Session,
    order_id: UUID,
    *,
    kitchen_id: Optional[UUID] = None,
    station_id: Optional[UUID] = None,
    staff_user_id: Optional[UUID] = None,
    role_scope: str = "kitchen",
    actor_user_id: UUID,
) -> dict:
    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    if kitchen_id:
        kit = db.get(Kitchen, kitchen_id)
        if not kit or kit.canteen_id != order.canteen_id:
            raise HTTPException(status_code=400, detail="Invalid kitchen for order canteen")
        order.kitchen_id = kitchen_id
    if station_id:
        st = db.scalar(
            select(KitchenStation)
            .join(Kitchen, Kitchen.id == KitchenStation.kitchen_id)
            .where(KitchenStation.id == station_id, Kitchen.canteen_id == order.canteen_id)
        )
        if not st:
            raise HTTPException(status_code=400, detail="Invalid kitchen station for order canteen")
        if not kitchen_id:
            order.kitchen_id = st.kitchen_id
    if staff_user_id:
        usr = db.get(User, staff_user_id)
        if not usr or not usr.is_active:
            raise HTTPException(status_code=404, detail="Assigned staff user not found")

    assignment = db.scalar(
        select(OrderAssignment).where(
            OrderAssignment.order_id == order.id,
            OrderAssignment.role_scope == role_scope,
        )
    )
    if assignment:
        if kitchen_id is not None or station_id is not None:
            assignment.kitchen_id = kitchen_id or order.kitchen_id
        if station_id is not None:
            assignment.station_id = station_id
        if staff_user_id is not None:
            assignment.staff_user_id = staff_user_id
    else:
        assignment = OrderAssignment(
            order_id=order.id,
            kitchen_id=kitchen_id or order.kitchen_id,
            station_id=station_id,
            staff_user_id=staff_user_id,
            role_scope=role_scope,
        )
        db.add(assignment)

    record_audit_log(
        db,
        action="kitchen.order_assigned",
        entity_type="order",
        entity_id=order.order_number,
        actor_user_id=actor_user_id,
        details={
            "kitchen_id": str(assignment.kitchen_id) if assignment.kitchen_id else None,
            "station_id": str(assignment.station_id) if assignment.station_id else None,
            "staff_user_id": str(assignment.staff_user_id) if assignment.staff_user_id else None,
            "role_scope": role_scope,
        },
    )
    db.commit()
    db.refresh(assignment)
    emit_order_event_sync(
        str(order.canteen_id),
        str(order.id),
        "order.assigned",
        {
            "order_number": order.order_number,
            "station_id": str(assignment.station_id) if assignment.station_id else None,
            "kitchen_id": str(assignment.kitchen_id) if assignment.kitchen_id else None,
        },
    )
    return {
        "id": str(assignment.id),
        "order_id": str(assignment.order_id),
        "kitchen_id": str(assignment.kitchen_id) if assignment.kitchen_id else None,
        "station_id": str(assignment.station_id) if assignment.station_id else None,
        "staff_user_id": str(assignment.staff_user_id) if assignment.staff_user_id else None,
        "role_scope": assignment.role_scope,
    }
