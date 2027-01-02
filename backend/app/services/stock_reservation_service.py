"""Real-Time Atomic Stock Reservation, Expiry Sweeper & Automatic Refund Protection Service.

Core Invariant:
    ONE AVAILABLE ITEM = ONE SUCCESSFUL STOCK RESERVATION = AT MOST ONE FULFILLED PURCHASE = ONE PICKUP TOKEN.

Works across ALL menu items (`FoodItem.stock_quantity` / `FoodItem.reserved_quantity`) AND remains
fully integrated with recipe-based ingredient inventory (`InventoryItem`) where recipes exist.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.core.cache import invalidate_menu
from app.core.config import settings
from app.core.time_utils import today_college
from app.integrations.razorpay_client import razorpay_gateway
from app.models.menu import FoodItem
from app.models.order import Order, OrderStatusHistory, SlotReservation
from app.models.payment import Payment
from app.models.stock_reservation import (
    InventoryTransaction,
    OrderPaymentEvent,
    RefundTransaction,
    ReservationItem,
    StockReservation,
)
from app.models.system import SecurityAlert
from app.services.audit_service import record_audit_log

logger = logging.getLogger("collegebites.stock_reservation")

SOLD_OUT_MESSAGE = "Sorry! This item has just sold out. Please update your cart."
RESERVED_MESSAGE = "Your items are reserved. Complete payment within 5 minutes."
PAYMENT_SUCCESS_MESSAGE = "Payment successful! Your order is confirmed."
PAYMENT_FAILED_MESSAGE = "Payment unsuccessful. Your reservation will be released after payment status verification."
REFUND_INITIATED_MESSAGE = (
    "Your payment was received, but the item is no longer available. A refund has been initiated."
)

ACTIVE_RESERVATION_STATUSES = ("RESERVED", "PAYMENT_PENDING")
TERMINAL_RELEASED_STATUSES = ("RELEASED", "EXPIRED", "PAYMENT_FAILED", "REFUND_PENDING", "REFUNDED")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _is_postgresql(db: Session) -> bool:
    try:
        bind = db.get_bind()
        return bind is not None and bind.dialect.name == "postgresql"
    except Exception:
        return False


def get_reservation_ttl_minutes() -> int:
    return max(1, int(getattr(settings, "STOCK_RESERVATION_TTL_MINUTES", 5)))


def _new_reservation_code() -> str:
    day = today_college().strftime("%Y%m%d")
    return f"RES-{day}-{secrets.token_hex(4).upper()}"


def _new_refund_reference() -> str:
    day = today_college().strftime("%Y%m%d")
    return f"RFND-{day}-{secrets.token_hex(4).upper()}"


def record_order_payment_event(
    db: Session,
    *,
    order_id: UUID,
    event_type: str,
    source: str,
    canteen_id: Optional[UUID] = None,
    payment_id: Optional[UUID] = None,
    reservation_id: Optional[UUID] = None,
    refund_id: Optional[UUID] = None,
    status_before: Optional[str] = None,
    status_after: Optional[str] = None,
    external_reference: Optional[str] = None,
    details: Optional[dict[str, Any]] = None,
) -> OrderPaymentEvent:
    ev = OrderPaymentEvent(
        order_id=order_id,
        canteen_id=canteen_id,
        payment_id=payment_id,
        reservation_id=reservation_id,
        refund_id=refund_id,
        event_type=event_type[:64],
        source=source[:48],
        status_before=status_before[:40] if status_before else None,
        status_after=status_after[:40] if status_after else None,
        external_reference=external_reference[:120] if external_reference else None,
        details_json=details or {},
    )
    db.add(ev)
    return ev


def _record_inv_tx(
    db: Session,
    *,
    canteen_id: UUID,
    transaction_type: str,
    quantity_delta: int,
    food_item_id: Optional[UUID] = None,
    inventory_item_id: Optional[UUID] = None,
    order_id: Optional[UUID] = None,
    reservation_id: Optional[UUID] = None,
    stock_before: Optional[int] = None,
    stock_after: Optional[int] = None,
    reserved_before: Optional[int] = None,
    reserved_after: Optional[int] = None,
    actor_user_id: Optional[UUID] = None,
    notes: Optional[str] = None,
) -> InventoryTransaction:
    tx = InventoryTransaction(
        canteen_id=canteen_id,
        food_item_id=food_item_id,
        inventory_item_id=inventory_item_id,
        order_id=order_id,
        reservation_id=reservation_id,
        transaction_type=transaction_type,
        quantity_delta=int(quantity_delta),
        stock_before=stock_before,
        stock_after=stock_after,
        reserved_before=reserved_before,
        reserved_after=reserved_after,
        actor_user_id=actor_user_id,
        notes=(notes or "")[:255] or None,
    )
    db.add(tx)
    return tx


def _atomic_reserve_food_item(db: Session, food_item_id: UUID, qty: int) -> bool:
    """Atomically increment FoodItem.reserved_quantity iff enough stock is available."""
    stmt = (
        update(FoodItem)
        .where(
            FoodItem.id == food_item_id,
            FoodItem.is_active.is_(True),
            FoodItem.is_available.is_(True),
            or_(
                FoodItem.available_portions.is_(None),
                (FoodItem.available_portions - FoodItem.reserved_quantity) >= qty,
            ),
        )
        .values(reserved_quantity=FoodItem.reserved_quantity + qty)
    )
    res = db.execute(stmt)
    return int(res.rowcount or 0) == 1


def reserve_stock_for_checkout(
    db: Session,
    *,
    order: Order,
    aggregated_items: list[tuple[UUID, str, int, Decimal]],
    canteen_id: UUID,
    user_id: Optional[UUID],
    guest_session_id: Optional[str],
    ttl_minutes: Optional[int] = None,
) -> StockReservation:
    """Atomically reserve stock for ALL items in an order using deterministic lock ordering.

    Raises HTTP 409 Conflict (rolling back earlier reservations in the same transaction)
    if any item is sold out or has insufficient available quantity.
    """
    now = _utcnow()
    eff_ttl = max(1, int(ttl_minutes if ttl_minutes is not None else get_reservation_ttl_minutes()))
    expires_at = now + timedelta(minutes=eff_ttl)

    # Sort deterministically by food_item_id to prevent deadlocks across concurrent multi-item orders.
    sorted_items = sorted(aggregated_items, key=lambda row: str(row[0]))

    reservation = StockReservation(
        reservation_code=_new_reservation_code(),
        order_id=order.id,
        user_id=user_id,
        guest_session_id=guest_session_id,
        canteen_id=canteen_id,
        status="RESERVED",
        expires_at=expires_at,
        metadata_json={"ttl_minutes": eff_ttl, "item_count": len(sorted_items)},
    )
    db.add(reservation)
    db.flush()

    reserved_snapshots: list[tuple[UUID, str, int, Decimal, Optional[int], int]] = []
    for fid, item_name, qty, unit_price in sorted_items:
        qty_int = int(qty)
        if qty_int <= 0:
            continue
        ok = _atomic_reserve_food_item(db, fid, qty_int)
        if not ok:
            # Opportunistically sweep expired unpaid reservations ONLY for this contended item.
            try:
                release_expired_stock_reservations(
                    db, food_item_ids=[fid], limit=20, check_gateway=False, commit_changes=False
                )
            except Exception as sweep_exc:
                logger.warning("Opportunistic expiry sweep failed for item %s: %s", fid, sweep_exc)
            ok = _atomic_reserve_food_item(db, fid, qty_int)

        if not ok:
            item_row = db.get(FoodItem, fid)
            if item_row is not None and item_row.available_portions is not None:
                avail = max(0, int(item_row.available_portions) - int(item_row.reserved_quantity or 0))
                if avail <= 0:
                    raise HTTPException(
                        status_code=409,
                        detail=f"{SOLD_OUT_MESSAGE} ({item_name})",
                    )
                raise HTTPException(
                    status_code=409,
                    detail=f"Sorry! Only {avail} of {item_name} remaining. Please update your cart.",
                )
            raise HTTPException(
                status_code=409,
                detail=f"{SOLD_OUT_MESSAGE} ({item_name})",
            )

        # Read post-update snapshot for accurate audit logging
        refreshed = db.execute(
            select(FoodItem.available_portions, FoodItem.reserved_quantity).where(FoodItem.id == fid)
        ).one()
        stock_now, reserved_now = refreshed[0], int(refreshed[1] or 0)
        reserved_before = max(0, reserved_now - qty_int)
        reserved_snapshots.append((fid, item_name, qty_int, unit_price, stock_now, reserved_now))

        db.add(
            ReservationItem(
                reservation_id=reservation.id,
                order_id=order.id,
                food_item_id=fid,
                item_name=item_name[:160],
                quantity=qty_int,
                unit_price=unit_price,
                status="RESERVED",
            )
        )
        _record_inv_tx(
            db,
            canteen_id=canteen_id,
            food_item_id=fid,
            order_id=order.id,
            reservation_id=reservation.id,
            transaction_type="RESERVE",
            quantity_delta=-qty_int,
            stock_before=stock_now,
            stock_after=stock_now,
            reserved_before=reserved_before,
            reserved_after=reserved_now,
            actor_user_id=user_id,
            notes=f"Reserved for order {order.order_number}",
        )

    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=canteen_id,
        reservation_id=reservation.id,
        event_type="RESERVATION_CREATED",
        source="checkout",
        status_before=None,
        status_after="RESERVED",
        details={
            "reservation_code": reservation.reservation_code,
            "expires_at": expires_at.isoformat(),
            "items": [
                {"food_item_id": str(fid), "name": nm, "quantity": q}
                for fid, nm, q, _up, _sn, _rn in reserved_snapshots
            ],
        },
    )
    db.flush()
    return reservation


def mark_reservation_payment_pending(
    db: Session,
    *,
    order_id: UUID,
    payment_id: Optional[UUID],
    payment_reference: str,
    source: str = "checkout",
) -> Optional[StockReservation]:
    res = db.scalar(select(StockReservation).where(StockReservation.order_id == order_id))
    if res is None:
        return None
    prev = res.status
    if res.status == "RESERVED":
        res.status = "PAYMENT_PENDING"
    res.payment_reference = payment_reference
    record_order_payment_event(
        db,
        order_id=order_id,
        canteen_id=res.canteen_id,
        payment_id=payment_id,
        reservation_id=res.id,
        event_type="PAYMENT_INITIATED",
        source=source,
        status_before=prev,
        status_after=res.status,
        external_reference=payment_reference,
    )
    return res


def _get_reservation_locked(db: Session, order_id: UUID) -> Optional[StockReservation]:
    stmt = (
        select(StockReservation)
        .options(selectinload(StockReservation.items))
        .where(StockReservation.order_id == order_id)
    )
    if _is_postgresql(db):
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def confirm_reservation_on_payment(
    db: Session,
    *,
    order: Order,
    payment_id: Optional[UUID],
    provider_payment_id: Optional[str],
    source: str,
) -> tuple[bool, str, Optional[StockReservation]]:
    """Verify and atomically consume stock reservation BEFORE confirming order or issuing token.

    Returns `(fulfilled: bool, reason: str, reservation: Optional[StockReservation])`.
    """
    now = _utcnow()
    res = _get_reservation_locked(db, order.id)
    if res is None:
        return True, "legacy_order", None

    # Strictly idempotent: already deducted on a previous verify/webhook call.
    if res.status == "PAYMENT_SUCCESS":
        return True, "already_confirmed", res

    # Order already terminal or refunded/exception — never confirm or issue token.
    if order.status in ("CANCELLED", "REJECTED", "PAYMENT_EXCEPTION") or res.status in (
        "REFUND_PENDING",
        "REFUNDED",
    ):
        record_order_payment_event(
            db,
            order_id=order.id,
            canteen_id=res.canteen_id,
            payment_id=payment_id,
            reservation_id=res.id,
            event_type="PAYMENT_CAPTURED_UNFULFILLABLE",
            source=source,
            status_before=res.status,
            status_after=res.status,
            external_reference=provider_payment_id,
            details={"order_status": order.status},
        )
        return False, f"order_already_{order.status.lower()}", res

    sorted_items = sorted(res.items, key=lambda ri: str(ri.food_item_id))

    # Case 1: Active hold (RESERVED / PAYMENT_PENDING) — convert reserved -> deducted atomically.
    if res.status in ACTIVE_RESERVATION_STATUSES:
        try:
            with db.begin_nested():
                for ri in sorted_items:
                    if ri.status == "DEDUCTED":
                        continue
                    qty = int(ri.quantity)
                    food_row = db.execute(
                        select(FoodItem.available_portions, FoodItem.reserved_quantity).where(
                            FoodItem.id == ri.food_item_id
                        )
                    ).one_or_none()
                    if food_row is None:
                        raise RuntimeError(f"Food item {ri.food_item_id} missing")
                    stock_before, reserved_before = food_row[0], int(food_row[1] or 0)
                    if stock_before is not None:
                        upd = db.execute(
                            update(FoodItem)
                            .where(
                                FoodItem.id == ri.food_item_id,
                                FoodItem.available_portions >= qty,
                                FoodItem.reserved_quantity >= qty,
                            )
                            .values(
                                available_portions=FoodItem.available_portions - qty,
                                reserved_quantity=FoodItem.reserved_quantity - qty,
                            )
                        )
                        if int(upd.rowcount or 0) != 1:
                            raise RuntimeError(f"Insufficient held stock for {ri.item_name}")
                        stock_after = int(stock_before) - qty
                        reserved_after = int(reserved_before) - qty
                        if stock_after == 0:
                            db.execute(
                                update(FoodItem).where(FoodItem.id == ri.food_item_id).values(is_available=False)
                            )
                    else:
                        db.execute(
                            update(FoodItem)
                            .where(FoodItem.id == ri.food_item_id)
                            .values(
                                reserved_quantity=case(
                                    (FoodItem.reserved_quantity >= qty, FoodItem.reserved_quantity - qty),
                                    else_=0,
                                )
                            )
                        )
                        stock_after = None
                        reserved_after = max(0, reserved_before - qty)

                    ri.status = "DEDUCTED"
                    ri.deducted_at = now
                    _record_inv_tx(
                        db,
                        canteen_id=res.canteen_id,
                        food_item_id=ri.food_item_id,
                        order_id=order.id,
                        reservation_id=res.id,
                        transaction_type="DEDUCT",
                        quantity_delta=-qty,
                        stock_before=stock_before,
                        stock_after=stock_after,
                        reserved_before=reserved_before,
                        reserved_after=reserved_after,
                        notes=f"Deducted on confirmed payment for {order.order_number}",
                    )
        except RuntimeError as exc:
            logger.error("Failed to consume active reservation %s: %s", res.reservation_code, exc)
            record_order_payment_event(
                db,
                order_id=order.id,
                canteen_id=res.canteen_id,
                payment_id=payment_id,
                reservation_id=res.id,
                event_type="RESERVATION_CONSUME_FAILED",
                source=source,
                status_before=res.status,
                status_after=res.status,
                external_reference=provider_payment_id,
                details={"reason": str(exc)},
            )
            return False, str(exc), res

        prev = res.status
        res.status = "PAYMENT_SUCCESS"
        res.confirmed_at = now
        if provider_payment_id:
            res.payment_reference = provider_payment_id
        record_order_payment_event(
            db,
            order_id=order.id,
            canteen_id=res.canteen_id,
            payment_id=payment_id,
            reservation_id=res.id,
            event_type="RESERVATION_CONFIRMED",
            source=source,
            status_before=prev,
            status_after="PAYMENT_SUCCESS",
            external_reference=provider_payment_id,
        )
        invalidate_menu(res.canteen_id)
        return True, "confirmed", res

    # Case 2: Late / delayed capture after EXPIRED / RELEASED / PAYMENT_FAILED.
    # Try atomic all-or-nothing re-reservation & immediate deduction inside a savepoint.
    try:
        with db.begin_nested():
            for ri in sorted_items:
                qty = int(ri.quantity)
                food_row = db.execute(
                    select(FoodItem.available_portions, FoodItem.reserved_quantity, FoodItem.is_available, FoodItem.is_active).where(
                        FoodItem.id == ri.food_item_id
                    )
                ).one_or_none()
                if food_row is None or not food_row[2] or not food_row[3]:
                    raise RuntimeError(f"Item {ri.item_name} is no longer available")
                stock_before, reserved_before = food_row[0], int(food_row[1] or 0)
                if stock_before is not None:
                    upd = db.execute(
                        update(FoodItem)
                        .where(
                            FoodItem.id == ri.food_item_id,
                            FoodItem.is_active.is_(True),
                            FoodItem.is_available.is_(True),
                            (FoodItem.available_portions - FoodItem.reserved_quantity) >= qty,
                        )
                        .values(available_portions=FoodItem.available_portions - qty)
                    )
                    if int(upd.rowcount or 0) != 1:
                        raise RuntimeError(f"Stock exhausted for {ri.item_name}")
                    stock_after = int(stock_before) - qty
                    if stock_after == 0:
                        db.execute(
                            update(FoodItem).where(FoodItem.id == ri.food_item_id).values(is_available=False)
                        )
                else:
                    stock_after = None

                ri.status = "DEDUCTED"
                ri.deducted_at = now
                _record_inv_tx(
                    db,
                    canteen_id=res.canteen_id,
                    food_item_id=ri.food_item_id,
                    order_id=order.id,
                    reservation_id=res.id,
                    transaction_type="DEDUCT",
                    quantity_delta=-qty,
                    stock_before=stock_before,
                    stock_after=stock_after,
                    reserved_before=reserved_before,
                    reserved_after=reserved_before,
                    notes=f"Late payment fulfilled for {order.order_number}",
                )
    except RuntimeError as exc:
        record_order_payment_event(
            db,
            order_id=order.id,
            canteen_id=res.canteen_id,
            payment_id=payment_id,
            reservation_id=res.id,
            event_type="LATE_PAYMENT_STOCK_EXHAUSTED",
            source=source,
            status_before=res.status,
            status_after=res.status,
            external_reference=provider_payment_id,
            details={"reason": str(exc)},
        )
        return False, f"stock_exhausted_after_expiry:{exc}", res

    prev = res.status
    res.status = "PAYMENT_SUCCESS"
    res.confirmed_at = now
    if provider_payment_id:
        res.payment_reference = provider_payment_id
    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=res.canteen_id,
        payment_id=payment_id,
        reservation_id=res.id,
        event_type="LATE_PAYMENT_FULFILLED",
        source=source,
        status_before=prev,
        status_after="PAYMENT_SUCCESS",
        external_reference=provider_payment_id,
    )
    invalidate_menu(res.canteen_id)
    return True, "late_payment_fulfilled", res


def release_reservation_for_order(
    db: Session,
    *,
    order_id: UUID,
    target_status: str = "RELEASED",
    reason: str = "Released",
    source: str = "system",
    actor_user_id: Optional[UUID] = None,
) -> bool:
    """Idempotently release held stock for an unpaid order. Never decrements twice or touches deducted stock."""
    now = _utcnow()
    res = _get_reservation_locked(db, order_id)
    if res is None:
        return False
    if res.status in TERMINAL_RELEASED_STATUSES or res.status == "PAYMENT_SUCCESS":
        return False

    prev = res.status
    sorted_items = sorted(res.items, key=lambda ri: str(ri.food_item_id))
    for ri in sorted_items:
        if ri.status != "RESERVED":
            continue
        qty = int(ri.quantity)
        food_row = db.execute(
            select(FoodItem.available_portions, FoodItem.reserved_quantity).where(FoodItem.id == ri.food_item_id)
        ).one_or_none()
        stock_now = food_row[0] if food_row else None
        reserved_before = int(food_row[1] or 0) if food_row else 0
        db.execute(
            update(FoodItem)
            .where(FoodItem.id == ri.food_item_id)
            .values(
                reserved_quantity=case(
                    (FoodItem.reserved_quantity >= qty, FoodItem.reserved_quantity - qty),
                    else_=0,
                )
            )
        )
        reserved_after = max(0, reserved_before - qty)
        ri.status = "EXPIRED" if target_status == "EXPIRED" else "RELEASED"
        ri.released_at = now
        _record_inv_tx(
            db,
            canteen_id=res.canteen_id,
            food_item_id=ri.food_item_id,
            order_id=order_id,
            reservation_id=res.id,
            transaction_type="RELEASE",
            quantity_delta=qty,
            stock_before=stock_now,
            stock_after=stock_now,
            reserved_before=reserved_before,
            reserved_after=reserved_after,
            actor_user_id=actor_user_id,
            notes=reason,
        )

    order = db.get(Order, order_id)
    if order is not None:
        try:
            from app.services.inventory_service import release_inventory_reservation_for_order

            release_inventory_reservation_for_order(db, order)
        except Exception as exc:
            logger.warning("Recipe ingredient release skipped for order %s: %s", order_id, exc)

    res.status = target_status
    res.released_at = now
    if target_status == "EXPIRED":
        res.expired_at = now
    res.failure_reason = reason

    record_order_payment_event(
        db,
        order_id=order_id,
        canteen_id=res.canteen_id,
        reservation_id=res.id,
        event_type=f"RESERVATION_{target_status}",
        source=source,
        status_before=prev,
        status_after=target_status,
        details={"reason": reason},
    )
    invalidate_menu(res.canteen_id)
    return True


def re_reserve_stock_for_retry(
    db: Session,
    *,
    order: Order,
    ttl_minutes: Optional[int] = None,
) -> Optional[StockReservation]:
    """Re-reserve stock atomically when a student retries payment after expiry/release."""
    now = _utcnow()
    eff_ttl = max(1, int(ttl_minutes if ttl_minutes is not None else get_reservation_ttl_minutes()))
    res = _get_reservation_locked(db, order.id)
    if res is None:
        return None
    if res.status in ACTIVE_RESERVATION_STATUSES:
        res.expires_at = now + timedelta(minutes=eff_ttl)
        return res
    if res.status == "PAYMENT_SUCCESS":
        return res

    sorted_items = sorted(res.items, key=lambda ri: str(ri.food_item_id))
    for ri in sorted_items:
        qty = int(ri.quantity)
        ok = _atomic_reserve_food_item(db, ri.food_item_id, qty)
        if not ok:
            raise HTTPException(status_code=409, detail=f"{SOLD_OUT_MESSAGE} ({ri.item_name})")
        ri.status = "RESERVED"
        ri.released_at = None
        refreshed = db.execute(
            select(FoodItem.available_portions, FoodItem.reserved_quantity).where(FoodItem.id == ri.food_item_id)
        ).one()
        _record_inv_tx(
            db,
            canteen_id=res.canteen_id,
            food_item_id=ri.food_item_id,
            order_id=order.id,
            reservation_id=res.id,
            transaction_type="RESERVE",
            quantity_delta=-qty,
            stock_before=refreshed[0],
            stock_after=refreshed[0],
            reserved_before=max(0, int(refreshed[1] or 0) - qty),
            reserved_after=int(refreshed[1] or 0),
            notes=f"Re-reserved on payment retry for {order.order_number}",
        )

    prev = res.status
    res.status = "RESERVED"
    res.expires_at = now + timedelta(minutes=eff_ttl)
    res.released_at = None
    res.expired_at = None
    res.failure_reason = None
    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=res.canteen_id,
        reservation_id=res.id,
        event_type="RESERVATION_RE_RESERVED",
        source="payment_retry",
        status_before=prev,
        status_after="RESERVED",
        details={"expires_at": res.expires_at.isoformat()},
    )
    invalidate_menu(res.canteen_id)
    return res


def release_expired_stock_reservations(
    db: Session,
    *,
    food_item_ids: Optional[list[UUID]] = None,
    limit: int = 100,
    check_gateway: bool = True,
    commit_changes: bool = True,
) -> dict[str, int]:
    """Expire stale reservations ONLY after confirming payment is not captured or actively processing."""
    now = _utcnow()
    stats = {
        "checked": 0,
        "expired_released": 0,
        "skipped_confirmed": 0,
        "skipped_processing": 0,
        "reconciled_captured": 0,
        "skipped_gateway_uncertain": 0,
    }

    stmt = (
        select(StockReservation)
        .options(selectinload(StockReservation.items))
        .where(
            StockReservation.status.in_(ACTIVE_RESERVATION_STATUSES),
            StockReservation.expires_at <= now,
        )
        .order_by(StockReservation.expires_at.asc())
        .limit(limit)
    )
    if food_item_ids:
        sub = select(ReservationItem.reservation_id).where(ReservationItem.food_item_id.in_(food_item_ids))
        stmt = stmt.where(StockReservation.id.in_(sub))
    if _is_postgresql(db):
        stmt = stmt.with_for_update(skip_locked=True)

    expired_rows = list(db.scalars(stmt).all())
    for res in expired_rows:
        stats["checked"] += 1
        order = db.get(Order, res.order_id)
        if order is None:
            continue

        payment = db.scalar(
            select(Payment)
            .where(Payment.order_id == order.id)
            .order_by(Payment.created_at.desc())
        )

        # Guard 1: already confirmed/refunded in DB
        if order.payment_status in ("CONFIRMED", "PAID", "REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED") or (
            payment is not None and payment.status in ("CONFIRMED", "PAID", "REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED")
        ):
            stats["skipped_confirmed"] += 1
            continue

        # Guard 2: explicit in-flight processing marker on payment gateway metadata
        if payment is not None and isinstance(payment.gateway_metadata, dict):
            if payment.gateway_metadata.get("processing_in_flight") is True:
                stats["skipped_processing"] += 1
                continue

        # Guard 3: live gateway status check before releasing!
        if check_gateway and payment is not None and payment.provider_order_id and razorpay_gateway.use_live_api:
            try:
                gw_payments = razorpay_gateway.fetch_order_payments(payment.provider_order_id)
            except Exception as gw_exc:
                age_past_expiry = (now - (_as_utc(res.expires_at) or now)).total_seconds()
                if age_past_expiry < 600:
                    logger.warning("Gateway check uncertain for %s; deferring release: %s", res.reservation_code, gw_exc)
                    stats["skipped_gateway_uncertain"] += 1
                    continue
                gw_payments = []

            captured = next((p for p in gw_payments if str(p.get("status", "")).lower() == "captured"), None)
            authorized = next((p for p in gw_payments if str(p.get("status", "")).lower() in ("authorized", "created")), None)
            if captured is not None:
                try:
                    from app.services.payment_service import _finalize_confirmed_payment

                    _finalize_confirmed_payment(
                        db,
                        order=order,
                        payment=payment,
                        provider_payment_id=str(captured.get("id") or ""),
                        payment_method=str(captured.get("method") or "razorpay"),
                        payment_reference=str(captured.get("id") or payment.provider_order_id),
                        actor_user_id=order.customer_id,
                        raw_summary={"reconciled_by": "expiry_sweeper", "gateway_payment": captured},
                        allow_recover_payment_failed=True,
                    )
                    stats["reconciled_captured"] += 1
                except Exception as rec_exc:
                    logger.error("Failed reconciling captured payment during expiry sweep for %s: %s", order.id, rec_exc)
                    stats["skipped_gateway_uncertain"] += 1
                continue
            if authorized is not None:
                # Hold briefly while bank/gateway finishes capture.
                res.expires_at = now + timedelta(minutes=2)
                stats["skipped_processing"] += 1
                continue

        # Safe to expire and return stock to the pool.
        released = release_reservation_for_order(
            db,
            order_id=order.id,
            target_status="EXPIRED",
            reason="Stock reservation expired before payment completion",
            source="expiry_sweeper",
        )
        if released:
            stats["expired_released"] += 1
            if order.status in ("CREATED", "PAYMENT_PENDING"):
                prev_ord_status = order.status
                order.status = "PAYMENT_FAILED"
                order.payment_status = "FAILED"
                db.add(
                    OrderStatusHistory(
                        order_id=order.id,
                        from_status=prev_ord_status,
                        to_status="PAYMENT_FAILED",
                        reason="Stock reservation expired before payment completion",
                    )
                )
            if payment is not None and payment.status == "PENDING":
                payment.status = "FAILED"
                payment.failure_reason = "Reservation expired before payment completion"
            rollback_split_wallet_debit_if_any(
                db,
                order,
                reason="Stock reservation expired before payment completion",
                source="expiry_sweeper",
            )
            slot_res = db.scalar(
                select(SlotReservation).where(
                    SlotReservation.order_id == order.id,
                    SlotReservation.status == "reserved",
                )
            )
            if slot_res is not None:
                slot_res.status = "released"

    if commit_changes and (stats["expired_released"] > 0 or stats["reconciled_captured"] > 0):
        db.commit()
    return stats


def _create_refund_failure_alert(
    db: Session,
    *,
    order: Order,
    refund: RefundTransaction,
    error_message: str,
) -> None:
    try:
        db.add(
            SecurityAlert(
                alert_type="auto_refund_failed",
                severity="high",
                status="open",
                canteen_id=order.canteen_id,
                user_id=order.customer_id,
                order_id=order.id,
                title=f"Automatic Refund Failed • {order.order_number}",
                description=(
                    f"Refund {refund.refund_reference} (₹{refund.amount}) failed on attempt {refund.retry_count}: "
                    f"{error_message[:300]}"
                ),
                metadata_json={
                    "refund_id": str(refund.id),
                    "refund_reference": refund.refund_reference,
                    "original_provider_payment_id": refund.original_provider_payment_id,
                    "retry_count": refund.retry_count,
                },
            )
        )
        from app.services.notification_service import create_role_notifications

        create_role_notifications(
            db,
            roles=["super_admin", "college_admin", "canteen_manager"],
            canteen_id=order.canteen_id,
            event_type="payment_refund_failed",
            category="payment",
            priority="critical",
            title=f"Refund Action Needed • {order.order_number}",
            message=(
                f"Automatic refund {refund.refund_reference} (₹{refund.amount}) failed ({error_message[:140]}). "
                "It will retry automatically and is visible in Payment & Stock Monitor."
            ),
            event_id_base=f"refund_failed:{refund.id}:{refund.retry_count}",
            order_id=order.id,
        )
    except Exception as exc:
        logger.warning("Could not dispatch refund failure alert: %s", exc)


def _notify_customer_refund(
    db: Session,
    *,
    order: Order,
    refund: RefundTransaction,
) -> None:
    if not order.customer_id:
        return
    try:
        from app.services.notification_service import _create_notification

        _create_notification(
            db,
            user_id=order.customer_id,
            canteen_id=order.canteen_id,
            order_id=order.id,
            category="payment",
            priority="high",
            title=f"Refund Initiated • {order.order_number}",
            message=(
                f"{REFUND_INITIATED_MESSAGE} "
                f"Refund ref: {refund.refund_reference} (₹{refund.amount}) — Status: {refund.status}."
            ),
            event_type="payment_refund_initiated",
            dedup_key=f"refund_init:{refund.id}:{refund.status}",
            metadata_json={
                "order_number": order.order_number,
                "refund_reference": refund.refund_reference,
                "refund_status": refund.status,
                "refund_amount": str(refund.amount),
            },
        )
    except Exception as exc:
        logger.warning("Could not notify customer about refund %s: %s", refund.refund_reference, exc)


def _attempt_gateway_refund(
    db: Session,
    *,
    order: Order,
    payment: Optional[Payment],
    reservation: Optional[StockReservation],
    refund: RefundTransaction,
    source: str,
    actor_user_id: Optional[UUID] = None,
) -> RefundTransaction:
    now = _utcnow()
    prev_status = refund.status
    try:
        if refund.provider_refund_id and refund.status == "REFUND_PROCESSING":
            resp = razorpay_gateway.fetch_refund(
                refund.original_provider_payment_id or "",
                refund.provider_refund_id,
            )
        else:
            resp = razorpay_gateway.create_refund(
                provider_payment_id=refund.original_provider_payment_id or "",
                amount=Decimal(str(refund.amount)),
                idempotency_key=refund.idempotency_key,
                reason=refund.reason,
                notes={
                    "order_id": str(order.id),
                    "order_number": order.order_number,
                    "refund_reference": refund.refund_reference,
                },
            )
        gw_status = str(resp.get("status") or "pending").lower()
        if resp.get("provider_refund_id"):
            refund.provider_refund_id = str(resp["provider_refund_id"])
        refund.gateway_response_json = resp.get("raw") or resp

        if gw_status == "processed":
            refund.status = "REFUNDED"
            refund.completed_at = now
            refund.next_retry_at = None
            refund.failure_reason = None
            order.payment_status = "REFUNDED"
            if payment is not None:
                payment.status = "REFUNDED"
            if reservation is not None:
                reservation.status = "REFUNDED"
            record_order_payment_event(
                db,
                order_id=order.id,
                canteen_id=order.canteen_id,
                payment_id=payment.id if payment else None,
                reservation_id=reservation.id if reservation else None,
                refund_id=refund.id,
                event_type="REFUND_COMPLETED",
                source=source,
                status_before=prev_status,
                status_after="REFUNDED",
                external_reference=refund.provider_refund_id,
                details={"refund_reference": refund.refund_reference},
            )
        elif gw_status == "failed":
            raise RuntimeError(str((resp.get("raw") or {}).get("error_description") or "Gateway reported refund failed"))
        else:
            refund.status = "REFUND_PROCESSING"
            refund.next_retry_at = now + timedelta(seconds=int(settings.REFUND_RETRY_BASE_SECONDS))
            order.payment_status = "REFUND_PROCESSING"
            if payment is not None:
                payment.status = "REFUND_PROCESSING"
            record_order_payment_event(
                db,
                order_id=order.id,
                canteen_id=order.canteen_id,
                payment_id=payment.id if payment else None,
                reservation_id=reservation.id if reservation else None,
                refund_id=refund.id,
                event_type="REFUND_PROCESSING",
                source=source,
                status_before=prev_status,
                status_after="REFUND_PROCESSING",
                external_reference=refund.provider_refund_id,
                details={"refund_reference": refund.refund_reference},
            )
    except Exception as exc:
        err_msg = str(exc)[:500]
        is_ambiguous_timeout = any(
            tok in err_msg.lower()
            for tok in ("timeout", "timed out", "readtimeout", "connecttimeout", "connection aborted", "connection reset")
        )
        if is_ambiguous_timeout:
            # Ambiguous network timeout: mark REFUND_PROCESSING so reconciliation verifies before any retry
            # (prevents blind duplicate refund submission!).
            refund.status = "REFUND_PROCESSING"
            refund.retry_count = int(refund.retry_count or 0) + 1
            refund.failure_reason = f"Gateway timeout (verifying status before retry): {err_msg}"[:500]
            refund.next_retry_at = now + timedelta(seconds=max(30, int(settings.REFUND_RETRY_BASE_SECONDS)))
            order.payment_status = "REFUND_PROCESSING"
            if payment is not None:
                payment.status = "REFUND_PROCESSING"
            record_order_payment_event(
                db,
                order_id=order.id,
                canteen_id=order.canteen_id,
                payment_id=payment.id if payment else None,
                reservation_id=reservation.id if reservation else None,
                refund_id=refund.id,
                event_type="REFUND_TIMEOUT_RECONCILE_PENDING",
                source=source,
                status_before=prev_status,
                status_after="REFUND_PROCESSING",
                external_reference=refund.original_provider_payment_id,
                details={"error": err_msg, "retry_count": refund.retry_count},
            )
        else:
            refund.status = "REFUND_FAILED"
            refund.retry_count = int(refund.retry_count or 0) + 1
            refund.failure_reason = err_msg
            if refund.retry_count < int(refund.max_retries or settings.REFUND_MAX_RETRIES):
                backoff_s = int(settings.REFUND_RETRY_BASE_SECONDS) * (2 ** min(refund.retry_count - 1, 6))
                refund.next_retry_at = now + timedelta(seconds=backoff_s)
            else:
                refund.next_retry_at = None
            order.payment_status = "REFUND_PENDING"
            if payment is not None:
                payment.status = "REFUND_FAILED"
            record_order_payment_event(
                db,
                order_id=order.id,
                canteen_id=order.canteen_id,
                payment_id=payment.id if payment else None,
                reservation_id=reservation.id if reservation else None,
                refund_id=refund.id,
                event_type="REFUND_FAILED",
                source=source,
                status_before=prev_status,
                status_after="REFUND_FAILED",
                external_reference=refund.original_provider_payment_id,
                details={"error": err_msg, "retry_count": refund.retry_count},
            )
            _create_refund_failure_alert(db, order=order, refund=refund, error_message=err_msg)

    record_audit_log(
        db,
        action=f"auto_refund_{refund.status.lower()}",
        entity_type="refund_transaction",
        entity_id=str(refund.id),
        actor_user_id=actor_user_id,
        details={
            "order_id": str(order.id),
            "order_number": order.order_number,
            "refund_reference": refund.refund_reference,
            "provider_refund_id": refund.provider_refund_id,
            "status": refund.status,
            "retry_count": refund.retry_count,
        },
    )
    return refund


def initiate_automatic_refund(
    db: Session,
    *,
    order: Order,
    payment: Payment,
    reservation: Optional[StockReservation],
    provider_payment_id: str,
    reason: str,
    source: str,
    actor_user_id: Optional[UUID] = None,
) -> RefundTransaction:
    """Idempotently record PAYMENT_EXCEPTION and trigger automatic refund for a captured-but-unfulfillable payment."""
    now = _utcnow()
    clean_pid = (provider_payment_id or payment.provider_payment_id or "").strip()

    # Check existing refund idempotency record
    existing = None
    if clean_pid:
        existing = db.scalar(
            select(RefundTransaction).where(
                RefundTransaction.order_id == order.id,
                RefundTransaction.original_provider_payment_id == clean_pid,
            )
        )
    if existing is None:
        existing = db.scalar(
            select(RefundTransaction)
            .where(RefundTransaction.order_id == order.id)
            .order_by(RefundTransaction.created_at.desc())
        )
    if existing is not None and existing.status in ("REFUND_PROCESSING", "REFUNDED"):
        return existing

    # Release any remaining active hold so unfulfillable order never ties up stock.
    if reservation is not None and reservation.status in ACTIVE_RESERVATION_STATUSES:
        release_reservation_for_order(
            db,
            order_id=order.id,
            target_status="REFUND_PENDING",
            reason=reason,
            source=source,
            actor_user_id=actor_user_id,
        )
    elif reservation is not None and reservation.status != "REFUNDED":
        reservation.status = "REFUND_PENDING"
        reservation.failure_reason = reason

    order.status = "PAYMENT_EXCEPTION"
    order.payment_status = "REFUND_PENDING"
    payment.status = "REFUND_PENDING"
    if clean_pid:
        payment.provider_payment_id = clean_pid
    payment.failure_reason = reason[:255]

    if existing is None:
        idem_key = f"auto_refund:{order.id}:{clean_pid or payment.id}"
        refund = RefundTransaction(
            refund_reference=_new_refund_reference(),
            idempotency_key=idem_key[:160],
            order_id=order.id,
            user_id=order.customer_id,
            payment_id=payment.id,
            reservation_id=reservation.id if reservation else None,
            canteen_id=order.canteen_id,
            provider="razorpay",
            refund_method="razorpay",
            original_provider_payment_id=clean_pid or None,
            amount=Decimal(str(order.total_amount)).quantize(Decimal("0.01")),
            currency="INR",
            reason=reason[:255],
            status="REFUND_PENDING",
            is_partial=False,
            retry_count=0,
            max_retries=max(1, int(settings.REFUND_MAX_RETRIES)),
            initiated_at=now,
            initiated_by_user_id=actor_user_id,
        )
        try:
            with db.begin_nested():
                db.add(refund)
                db.flush()
        except IntegrityError:
            refund = db.scalar(
                select(RefundTransaction).where(RefundTransaction.idempotency_key == idem_key[:160])
            )
            if refund is None:
                raise
            return refund
    else:
        refund = existing
        refund.status = "REFUND_PENDING"

    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=order.canteen_id,
        payment_id=payment.id,
        reservation_id=reservation.id if reservation else None,
        refund_id=refund.id,
        event_type="REFUND_INITIATED",
        source=source,
        status_before="PAYMENT_CAPTURED",
        status_after="REFUND_PENDING",
        external_reference=clean_pid or None,
        details={"refund_reference": refund.refund_reference, "reason": reason, "amount": str(refund.amount)},
    )
    db.flush()

    refund = _attempt_gateway_refund(
        db,
        order=order,
        payment=payment,
        reservation=reservation,
        refund=refund,
        source=source,
        actor_user_id=actor_user_id,
    )
    _notify_customer_refund(db, order=order, refund=refund)
    return refund


def retry_failed_refunds(
    db: Session,
    *,
    limit: int = 25,
    force_refund_id: Optional[UUID] = None,
    actor_user_id: Optional[UUID] = None,
    commit_changes: bool = True,
) -> dict[str, int]:
    """Retry due REFUND_FAILED/REFUND_PENDING refunds (or poll REFUND_PROCESSING) idempotently."""
    now = _utcnow()
    stats = {"checked": 0, "refunded": 0, "processing": 0, "failed": 0}
    if force_refund_id is not None:
        rows = list(db.scalars(select(RefundTransaction).where(RefundTransaction.id == force_refund_id)).all())
    else:
        rows = list(
            db.scalars(
                select(RefundTransaction)
                .where(
                    RefundTransaction.status.in_(("REFUND_PENDING", "REFUND_FAILED", "REFUND_PROCESSING")),
                    RefundTransaction.retry_count < RefundTransaction.max_retries,
                    or_(
                        RefundTransaction.next_retry_at.is_(None),
                        RefundTransaction.next_retry_at <= now,
                    ),
                )
                .order_by(RefundTransaction.created_at.asc())
                .limit(limit)
            ).all()
        )
    for refund in rows:
        if refund.status == "REFUNDED":
            continue
        stats["checked"] += 1
        order = db.get(Order, refund.order_id)
        if order is None:
            continue
        payment = db.get(Payment, refund.payment_id) if refund.payment_id else None
        reservation = db.get(StockReservation, refund.reservation_id) if refund.reservation_id else None
        if refund.refund_method == "wallet":
            updated = process_wallet_refund_for_tx(
                db,
                order=order,
                payment=payment,
                reservation=reservation,
                refund=refund,
                source="admin_manual_retry" if force_refund_id else "refund_worker",
                actor_user_id=actor_user_id,
            )
        else:
            updated = _attempt_gateway_refund(
                db,
                order=order,
                payment=payment,
                reservation=reservation,
                refund=refund,
                source="admin_manual_retry" if force_refund_id else "refund_worker",
                actor_user_id=actor_user_id,
            )
        if updated.status == "REFUNDED":
            stats["refunded"] += 1
        elif updated.status == "REFUND_PROCESSING":
            stats["processing"] += 1
        else:
            stats["failed"] += 1
    if commit_changes and stats["checked"] > 0:
        db.commit()
    return stats


def handle_razorpay_refund_webhook(
    db: Session,
    *,
    event_type: str,
    refund_entity: dict[str, Any],
    payment_entity: dict[str, Any],
) -> Optional[RefundTransaction]:
    """Process Razorpay `refund.created` / `refund.processed` / `refund.failed` webhooks idempotently."""
    now = _utcnow()
    provider_refund_id = str(refund_entity.get("id") or "").strip()
    provider_payment_id = str(refund_entity.get("payment_id") or payment_entity.get("id") or "").strip()

    refund = None
    if provider_refund_id:
        refund = db.scalar(
            select(RefundTransaction).where(RefundTransaction.provider_refund_id == provider_refund_id)
        )
    if refund is None and provider_payment_id:
        refund = db.scalar(
            select(RefundTransaction).where(RefundTransaction.original_provider_payment_id == provider_payment_id)
        )
    if refund is None:
        return None

    order = db.get(Order, refund.order_id)
    payment = db.get(Payment, refund.payment_id) if refund.payment_id else None
    reservation = db.get(StockReservation, refund.reservation_id) if refund.reservation_id else None

    if provider_refund_id:
        refund.provider_refund_id = provider_refund_id
    refund.gateway_response_json = refund_entity
    prev = refund.status

    if event_type == "refund.processed":
        refund.status = "REFUNDED"
        refund.completed_at = now
        refund.next_retry_at = None
        if order is not None:
            order.payment_status = "REFUNDED"
        if payment is not None:
            payment.status = "REFUNDED"
        if reservation is not None:
            reservation.status = "REFUNDED"
    elif event_type == "refund.failed":
        if refund.status != "REFUNDED":
            refund.status = "REFUND_FAILED"
            refund.failure_reason = str(refund_entity.get("error_description") or "Webhook refund.failed")[:500]
            if order is not None:
                order.payment_status = "REFUND_PENDING"
            if payment is not None:
                payment.status = "REFUND_FAILED"
    else:
        if refund.status not in ("REFUNDED", "REFUND_FAILED"):
            refund.status = "REFUND_PROCESSING"
            if order is not None:
                order.payment_status = "REFUND_PROCESSING"
            if payment is not None:
                payment.status = "REFUND_PROCESSING"

    if order is not None:
        record_order_payment_event(
            db,
            order_id=order.id,
            canteen_id=order.canteen_id,
            payment_id=payment.id if payment else None,
            reservation_id=reservation.id if reservation else None,
            refund_id=refund.id,
            event_type=f"WEBHOOK_{event_type.upper().replace('.', '_')}",
            source="razorpay_webhook",
            status_before=prev,
            status_after=refund.status,
            external_reference=provider_refund_id or provider_payment_id,
        )
    db.flush()
    return refund


def adjust_item_stock(
    db: Session,
    *,
    food_item_id: UUID,
    stock_quantity: Optional[int],
    actor_user_id: Optional[UUID],
    notes: str = "Manual stock update",
) -> FoodItem:
    item = db.get(FoodItem, food_item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Food item not found")
    reserved = int(item.reserved_quantity or 0)
    if stock_quantity is not None:
        if stock_quantity < 0:
            raise HTTPException(status_code=400, detail="stock_quantity cannot be negative")
        if stock_quantity < reserved:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot set stock ({stock_quantity}) below currently reserved quantity ({reserved}).",
            )
    before = item.available_portions
    item.available_portions = stock_quantity
    if stock_quantity is not None:
        if stock_quantity == 0:
            item.is_available = False
        elif stock_quantity > 0 and before == 0 and not item.insufficient_ingredients:
            item.is_available = True
    delta = (stock_quantity - before) if (stock_quantity is not None and before is not None) else 0
    _record_inv_tx(
        db,
        canteen_id=item.canteen_id,
        food_item_id=item.id,
        transaction_type="ADJUST",
        quantity_delta=delta,
        stock_before=before,
        stock_after=stock_quantity,
        reserved_before=reserved,
        reserved_after=reserved,
        actor_user_id=actor_user_id,
        notes=notes,
    )
    record_audit_log(
        db,
        action="food_item_stock_adjusted",
        entity_type="food_item",
        entity_id=str(item.id),
        actor_user_id=actor_user_id,
        details={"item_name": item.name, "stock_before": before, "stock_after": stock_quantity, "reserved": reserved},
    )
    db.commit()
    db.refresh(item)
    invalidate_menu(item.canteen_id)
    return item


def rollback_split_wallet_debit_if_any(
    db: Session,
    order: Order,
    *,
    reason: str = "External payment failed or expired",
    source: str = "split_payment_rollback",
) -> Optional[Decimal]:
    """Idempotently restore any wallet portion debited for a split-payment order that failed before confirmation."""
    applied = Decimal(str(getattr(order, "wallet_amount_applied", Decimal("0.00")) or "0.00")).quantize(Decimal("0.01"))
    if applied <= Decimal("0.00") or order.customer_id is None or order.payment_status == "CONFIRMED":
        return None
    from app.services.wallet_service import credit_wallet

    rollback_ref = f"refund:split_rollback:{order.id}"
    _wallet, tx, created = credit_wallet(
        db,
        user_id=order.customer_id,
        amount=applied,
        entry_type="refund",
        reference=rollback_ref,
        order_id=order.id,
        description=f"Split-payment wallet restore for {order.order_number}: {reason}"[:255],
        metadata_json={"source": source, "order_number": order.order_number, "original_debit_ref": order.wallet_debit_reference},
    )
    if created:
        record_order_payment_event(
            db,
            order_id=order.id,
            canteen_id=order.canteen_id,
            event_type="SPLIT_WALLET_RESTORED",
            source=source,
            status_before="WALLET_DEBITED",
            status_after="WALLET_RESTORED",
            external_reference=tx.reference,
            details={"restored_amount": str(applied), "reason": reason},
        )
        record_audit_log(
            db,
            action="wallet.split_debit_restored",
            entity_type="order",
            entity_id=order.order_number,
            actor_user_id=order.customer_id,
            details={"amount": str(applied), "reference": rollback_ref, "reason": reason},
        )
    return applied if created else Decimal("0.00")


def get_order_refund_totals(db: Session, order_id: UUID) -> dict[str, Decimal]:
    """Return total captured/refundable amount, committed refunded amount, and remaining refundable balance."""
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    captured_total = Decimal(str(order.total_amount or "0.00")).quantize(Decimal("0.01"))
    committed = db.scalar(
        select(func.coalesce(func.sum(RefundTransaction.amount), 0)).where(
            RefundTransaction.order_id == order_id,
            RefundTransaction.status.in_(("REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED", "REFUND_FAILED")),
        )
    )
    committed_dec = Decimal(str(committed or "0.00")).quantize(Decimal("0.01"))
    remaining = max(Decimal("0.00"), (captured_total - committed_dec).quantize(Decimal("0.01")))
    return {
        "order_total": captured_total,
        "committed_refunded": committed_dec,
        "remaining_refundable": remaining,
    }


def process_wallet_refund_for_tx(
    db: Session,
    *,
    order: Order,
    payment: Optional[Payment],
    reservation: Optional[StockReservation],
    refund: RefundTransaction,
    source: str,
    actor_user_id: Optional[UUID] = None,
) -> RefundTransaction:
    """Atomically credit a logged-in customer's CollegeBites wallet for a RefundTransaction.
    Strictly idempotent via `wallet_transaction_id` unique link AND `wallet_transactions.reference`.
    """
    if refund.status == "REFUNDED" and refund.wallet_transaction_id is not None:
        return refund
    if order.customer_id is None:
        raise HTTPException(
            status_code=400,
            detail="CollegeBites Wallet refund is available only for logged-in student/user accounts.",
        )
    from app.services.wallet_service import credit_wallet

    now = _utcnow()
    prev_status = refund.status
    wallet_ref = f"refund_tx:{refund.id}"
    _wallet, tx, created = credit_wallet(
        db,
        user_id=order.customer_id,
        amount=Decimal(str(refund.amount)),
        entry_type="refund",
        reference=wallet_ref,
        order_id=order.id,
        payment_id=payment.id if payment else None,
        description=f"Wallet refund for {order.order_number}: {refund.reason}"[:255],
        metadata_json={"refund_id": str(refund.id), "refund_reference": refund.refund_reference, "source": source},
    )
    refund.provider = "wallet"
    refund.refund_method = "wallet"
    refund.user_id = order.customer_id
    refund.wallet_transaction_id = tx.id
    refund.provider_refund_id = wallet_ref
    refund.status = "REFUNDED"
    refund.completed_at = now
    refund.next_retry_at = None
    refund.failure_reason = None
    db.flush()

    totals = get_order_refund_totals(db, order.id)
    fully_refunded = totals["remaining_refundable"] <= Decimal("0.00")
    order.payment_status = "REFUNDED" if fully_refunded else "PARTIALLY_REFUNDED"
    if payment is not None:
        payment.status = "REFUNDED" if fully_refunded else "PARTIALLY_REFUNDED"
    if reservation is not None and fully_refunded:
        reservation.status = "REFUNDED"

    if created:
        record_order_payment_event(
            db,
            order_id=order.id,
            canteen_id=order.canteen_id,
            payment_id=payment.id if payment else None,
            reservation_id=reservation.id if reservation else None,
            refund_id=refund.id,
            event_type="REFUND_WALLET_CREDITED",
            source=source,
            status_before=prev_status,
            status_after="REFUNDED",
            external_reference=wallet_ref,
            details={
                "refund_reference": refund.refund_reference,
                "amount": str(refund.amount),
                "wallet_transaction_id": str(tx.id),
                "is_partial": bool(refund.is_partial),
            },
        )
        record_audit_log(
            db,
            action="auto_refund_wallet_credited",
            entity_type="refund_transaction",
            entity_id=str(refund.id),
            actor_user_id=actor_user_id or order.customer_id,
            details={
                "order_number": order.order_number,
                "refund_reference": refund.refund_reference,
                "wallet_transaction_id": str(tx.id),
                "amount": str(refund.amount),
            },
        )
    return refund


def create_refund_request(
    db: Session,
    *,
    order_id: UUID,
    amount: Optional[Decimal] = None,
    method: str = "razorpay",
    reason: str = "Eligible refund request",
    idempotency_key: Optional[str] = None,
    actor_user_id: Optional[UUID] = None,
    source: str = "admin_refund_api",
) -> RefundTransaction:
    """Create a full or partial refund with strict cumulative over-refund prevention and idempotency."""
    clean_method = (method or "razorpay").strip().lower()
    if clean_method not in ("wallet", "razorpay"):
        raise HTTPException(status_code=400, detail="Refund method must be 'wallet' or 'razorpay'")

    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")

    if order.payment_status not in ("CONFIRMED", "PAID", "PARTIALLY_REFUNDED", "REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED"):
        raise HTTPException(status_code=409, detail="Refund can only be created for captured/paid orders")

    if clean_method == "wallet" and order.customer_id is None:
        raise HTTPException(status_code=400, detail="Wallet refunds require a logged-in customer account")

    clean_idem = (idempotency_key or "").strip()[:160]
    if clean_idem:
        existing = db.scalar(select(RefundTransaction).where(RefundTransaction.idempotency_key == clean_idem))
        if existing is not None:
            return existing

    totals = get_order_refund_totals(db, order.id)
    req_amount = (
        Decimal(str(amount)).quantize(Decimal("0.01"))
        if amount is not None
        else totals["remaining_refundable"]
    )
    if req_amount <= Decimal("0.00"):
        raise HTTPException(status_code=409, detail="No refundable amount remaining for this order")
    if req_amount > totals["remaining_refundable"]:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Refund amount ₹{req_amount} exceeds remaining refundable balance "
                f"₹{totals['remaining_refundable']} (already committed: ₹{totals['committed_refunded']})"
            ),
        )

    payment = db.scalar(
        select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at.desc())
    )
    reservation = db.scalar(select(StockReservation).where(StockReservation.order_id == order.id))
    is_partial = req_amount < totals["order_total"]
    final_idem = clean_idem or f"manual_refund:{order.id}:{secrets.token_hex(6)}"
    now = _utcnow()

    refund = RefundTransaction(
        refund_reference=_new_refund_reference(),
        idempotency_key=final_idem,
        order_id=order.id,
        user_id=order.customer_id,
        payment_id=payment.id if payment else None,
        reservation_id=reservation.id if reservation else None,
        canteen_id=order.canteen_id,
        provider=clean_method,
        refund_method=clean_method,
        original_provider_payment_id=(payment.provider_payment_id if payment else None),
        amount=req_amount,
        currency="INR",
        reason=(reason or "Eligible refund request")[:255],
        status="REFUND_PENDING",
        is_partial=is_partial,
        retry_count=0,
        max_retries=max(1, int(settings.REFUND_MAX_RETRIES)),
        initiated_at=now,
        initiated_by_user_id=actor_user_id,
    )
    try:
        with db.begin_nested():
            db.add(refund)
            db.flush()
    except IntegrityError:
        existing = db.scalar(select(RefundTransaction).where(RefundTransaction.idempotency_key == final_idem))
        if existing is not None:
            return existing
        raise

    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=order.canteen_id,
        payment_id=payment.id if payment else None,
        reservation_id=reservation.id if reservation else None,
        refund_id=refund.id,
        event_type="REFUND_REQUEST_CREATED",
        source=source,
        status_before=order.payment_status,
        status_after="REFUND_PENDING",
        details={"method": clean_method, "amount": str(req_amount), "is_partial": is_partial, "reason": reason},
    )

    if clean_method == "wallet":
        refund = process_wallet_refund_for_tx(
            db,
            order=order,
            payment=payment,
            reservation=reservation,
            refund=refund,
            source=source,
            actor_user_id=actor_user_id,
        )
    else:
        if not refund.original_provider_payment_id:
            refund.status = "REFUND_FAILED"
            refund.failure_reason = "No original Razorpay payment ID available for gateway refund"
            _create_refund_failure_alert(db, order=order, refund=refund, error_message=refund.failure_reason)
        else:
            refund = _attempt_gateway_refund(
                db,
                order=order,
                payment=payment,
                reservation=reservation,
                refund=refund,
                source=source,
                actor_user_id=actor_user_id,
            )

    _notify_customer_refund(db, order=order, refund=refund)
    db.commit()
    db.refresh(refund)
    return refund


def select_refund_method(
    db: Session,
    *,
    refund_id: UUID,
    method: str,
    actor_user_id: Optional[UUID] = None,
    is_admin: bool = False,
) -> RefundTransaction:
    """Allow eligible customer (or admin) to select Wallet or Original Payment Method (Razorpay).

    SECURITY: User-submitted refund requests (`user_req:*`) awaiting admin review
    only update the preferred method and stay `REFUND_PENDING` — a customer can NEVER
    self-approve a wallet credit or Razorpay payout.
    """
    clean_method = (method or "").strip().lower()
    if clean_method not in ("wallet", "razorpay"):
        raise HTTPException(status_code=400, detail="Refund method must be 'wallet' or 'razorpay'")

    refund = db.scalar(select(RefundTransaction).where(RefundTransaction.id == refund_id).with_for_update())
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    order = db.scalar(select(Order).where(Order.id == refund.order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")

    if not is_admin:
        if not actor_user_id or order.customer_id != actor_user_id:
            raise HTTPException(status_code=403, detail="Not authorized to select refund method for this order")

    if refund.status in ("REFUNDED", "REJECTED"):
        raise HTTPException(status_code=409, detail=f"This refund is already {refund.status} and cannot be modified")
    if refund.status == "REFUND_PROCESSING" and refund.provider_refund_id:
        raise HTTPException(
            status_code=409,
            detail="A Razorpay refund is already processing with the bank and cannot be switched",
        )
    if clean_method == "wallet" and order.customer_id is None:
        raise HTTPException(status_code=400, detail="Wallet refund is only available for logged-in accounts")

    payment = db.get(Payment, refund.payment_id) if refund.payment_id else None
    reservation = db.get(StockReservation, refund.reservation_id) if refund.reservation_id else None
    prev_method = refund.refund_method
    refund.refund_method = clean_method
    refund.provider = clean_method
    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=order.canteen_id,
        payment_id=payment.id if payment else None,
        reservation_id=reservation.id if reservation else None,
        refund_id=refund.id,
        event_type="REFUND_METHOD_SELECTED",
        source="admin" if is_admin else "customer",
        status_before=prev_method,
        status_after=clean_method,
        details={"refund_reference": refund.refund_reference, "amount": str(refund.amount)},
    )

    is_pending_user_request = (
        not is_admin
        and refund.status == "REFUND_PENDING"
        and str(refund.idempotency_key or "").startswith("user_req:")
    )
    if is_pending_user_request:
        db.commit()
        db.refresh(refund)
        return refund

    if clean_method == "wallet":
        refund = process_wallet_refund_for_tx(
            db,
            order=order,
            payment=payment,
            reservation=reservation,
            refund=refund,
            source="customer_wallet_selection" if not is_admin else "admin_wallet_selection",
            actor_user_id=actor_user_id,
        )
    else:
        refund = _attempt_gateway_refund(
            db,
            order=order,
            payment=payment,
            reservation=reservation,
            refund=refund,
            source="customer_razorpay_selection" if not is_admin else "admin_razorpay_selection",
            actor_user_id=actor_user_id,
        )

    db.commit()
    db.refresh(refund)
    return refund


def submit_user_refund_request(
    db: Session,
    *,
    order_id: UUID,
    user_id: UUID,
    method: str,
    reason: str,
) -> RefundTransaction:
    """Create a pending customer refund request for admin review. Never self-credits wallet or calls Razorpay."""
    clean_method = (method or "wallet").strip().lower()
    if clean_method not in ("wallet", "razorpay"):
        raise HTTPException(status_code=400, detail="Refund method must be 'wallet' or 'razorpay'")
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        raise HTTPException(status_code=400, detail="Please provide a brief reason for your refund request")

    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.is_guest or order.customer_id != user_id:
        raise HTTPException(status_code=403, detail="You can only request refunds for your own orders")
    if order.payment_status not in ("CONFIRMED", "PAID", "PARTIALLY_REFUNDED"):
        raise HTTPException(
            status_code=409,
            detail="Only paid orders are eligible to request a refund",
        )

    existing_active = db.scalar(
        select(RefundTransaction).where(
            RefundTransaction.order_id == order.id,
            RefundTransaction.status.in_(("REFUND_PENDING", "REFUND_PROCESSING", "REFUND_FAILED")),
        )
    )
    if existing_active is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A refund request ({existing_active.refund_reference}) is already {existing_active.status} for this order.",
        )

    totals = get_order_refund_totals(db, order.id)
    req_amount = totals["remaining_refundable"]
    if req_amount <= Decimal("0.00"):
        raise HTTPException(status_code=409, detail="This order has already been fully refunded")

    payment = db.scalar(
        select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at.desc())
    )
    reservation = db.scalar(select(StockReservation).where(StockReservation.order_id == order.id))
    now = _utcnow()
    refund = RefundTransaction(
        refund_reference=_new_refund_reference(),
        idempotency_key=f"user_req:{order.id}:{secrets.token_hex(6)}",
        order_id=order.id,
        user_id=user_id,
        payment_id=payment.id if payment else None,
        reservation_id=reservation.id if reservation else None,
        canteen_id=order.canteen_id,
        provider=clean_method,
        refund_method=clean_method,
        original_provider_payment_id=(payment.provider_payment_id if payment else None),
        amount=req_amount,
        currency="INR",
        reason=clean_reason[:255],
        status="REFUND_PENDING",
        is_partial=req_amount < totals["order_total"],
        retry_count=0,
        max_retries=max(1, int(settings.REFUND_MAX_RETRIES)),
        initiated_at=now,
        initiated_by_user_id=user_id,
    )
    db.add(refund)
    db.flush()

    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=order.canteen_id,
        payment_id=payment.id if payment else None,
        reservation_id=reservation.id if reservation else None,
        refund_id=refund.id,
        event_type="USER_REFUND_REQUESTED",
        source="customer",
        status_before=order.payment_status,
        status_after="REFUND_PENDING",
        details={
            "refund_reference": refund.refund_reference,
            "preferred_method": clean_method,
            "amount": str(req_amount),
            "reason": clean_reason[:255],
        },
    )
    record_audit_log(
        db,
        action="refund.user_requested",
        entity_type="refund_transaction",
        entity_id=str(refund.id),
        actor_user_id=user_id,
        details={
            "order_number": order.order_number,
            "refund_reference": refund.refund_reference,
            "method": clean_method,
            "amount": str(req_amount),
            "reason": clean_reason[:255],
        },
    )
    try:
        from app.services.notification_service import create_role_notifications

        create_role_notifications(
            db,
            roles=["super_admin", "college_admin", "canteen_manager"],
            canteen_id=order.canteen_id,
            event_type="user_refund_requested",
            category="payment",
            priority="high",
            title=f"Refund Request • {order.order_number}",
            message=f"Student requested ₹{req_amount} refund ({clean_method}): {clean_reason[:120]}",
            event_id_base=f"user_refund_req:{refund.id}",
            order_id=order.id,
        )
    except Exception as exc:
        logger.warning("Could not notify admins of user refund request %s: %s", refund.refund_reference, exc)

    db.commit()
    db.refresh(refund)
    return refund


def self_cancel_and_auto_refund_order(
    db: Session,
    *,
    order_id: UUID,
    user_id: UUID,
    method: str,
    reason: str = "Customer double-verified auto-refund before preparation",
) -> RefundTransaction:
    """Automatically cancel a pre-preparation paid order and immediately refund to Wallet or Original Payment Method.

    SECURITY: Caller MUST verify double confirmation (checkbox + 'REFUND' text + account password).
    Strictly restricted to pre-preparation orders (`PAYMENT_CONFIRMED`, `PLACED`, `ACCEPTED`).
    Revokes pickup token and QR code atomically so refunded food can never be collected.
    """
    from app.models.order import OrderCancellation, PickupSlot, SlotReservation
    from app.models.payment import OrderQRCode, PickupToken

    clean_method = (method or "wallet").strip().lower()
    if clean_method not in ("wallet", "razorpay"):
        raise HTTPException(status_code=400, detail="Refund method must be 'wallet' or 'razorpay'")

    order = db.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    if order.is_guest or order.customer_id != user_id:
        raise HTTPException(status_code=403, detail="You can only refund your own orders")
    if order.payment_status not in ("CONFIRMED", "PAID"):
        raise HTTPException(status_code=409, detail="Only confirmed paid orders are eligible for automatic refund")
    if order.status not in ("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED"):
        raise HTTPException(
            status_code=409,
            detail=f"Order is already {order.status}; automatic self-refund is only available before preparation starts. Use Request Refund for admin review.",
        )

    existing = db.scalar(
        select(RefundTransaction).where(
            RefundTransaction.order_id == order.id,
            RefundTransaction.status.in_(("REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED", "REFUND_FAILED")),
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=409,
            detail=f"A refund ({existing.refund_reference}) already exists for this order ({existing.status}).",
        )

    now = _utcnow()
    prev_status = order.status
    order.status = "CANCELLED"
    db.add(
        OrderStatusHistory(
            order_id=order.id,
            from_status=prev_status,
            to_status="CANCELLED",
            changed_by_user_id=user_id,
            reason=f"Customer double-verified auto-refund ({clean_method}): {reason[:160]}",
        )
    )

    # Revoke active pickup token and QR code so refunded order can NEVER be picked up
    tok = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
    if tok and tok.status == "ACTIVE":
        tok.status = "REVOKED"
    qr = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id))
    if qr and qr.revoked_at is None:
        qr.revoked_at = now
        qr.revocation_reason = "Customer auto-refund before preparation"

    resv = db.scalar(select(SlotReservation).where(SlotReservation.order_id == order.id))
    if resv and resv.status == "reserved":
        resv.status = "released"
        slot = db.scalar(select(PickupSlot).where(PickupSlot.id == resv.pickup_slot_id).with_for_update())
        if slot and slot.reserved_count > 0:
            slot.reserved_count -= 1

    if db.scalar(select(OrderCancellation.id).where(OrderCancellation.order_id == order.id)) is None:
        db.add(
            OrderCancellation(
                order_id=order.id,
                cancellation_type="cancelled",
                reason=reason[:255],
                cancelled_by_user_id=user_id,
                payment_retained=False,
                finance_note=f"Double-verified customer auto-refund via {clean_method}",
            )
        )

    payment = db.scalar(
        select(Payment).where(Payment.order_id == order.id).order_by(Payment.created_at.desc())
    )
    reservation = db.scalar(select(StockReservation).where(StockReservation.order_id == order.id))
    order_total = Decimal(str(order.total_amount)).quantize(Decimal("0.01"))
    split_wallet_applied = Decimal(str(getattr(order, "wallet_amount_applied", Decimal("0.00")) or "0.00")).quantize(
        Decimal("0.01")
    )

    # Split payment refunded to Razorpay: return wallet portion to wallet and remainder to Razorpay
    refund_amount = order_total
    if clean_method == "razorpay" and split_wallet_applied > Decimal("0.00") and split_wallet_applied < order_total:
        from app.services.wallet_service import credit_wallet

        credit_wallet(
            db,
            user_id=user_id,
            amount=split_wallet_applied,
            entry_type="refund",
            reference=f"split_cancel_wallet_restore:{order.id}",
            order_id=order.id,
            payment_id=payment.id if payment else None,
            description=f"Wallet portion restored for auto-refunded order {order.order_number}",
        )
        refund_amount = (order_total - split_wallet_applied).quantize(Decimal("0.01"))

    refund = RefundTransaction(
        refund_reference=_new_refund_reference(),
        idempotency_key=f"self_cancel_refund:{order.id}",
        order_id=order.id,
        user_id=user_id,
        payment_id=payment.id if payment else None,
        reservation_id=reservation.id if reservation else None,
        canteen_id=order.canteen_id,
        provider=clean_method,
        refund_method=clean_method,
        original_provider_payment_id=(payment.provider_payment_id if payment else None),
        amount=refund_amount,
        currency="INR",
        reason=reason[:255],
        status="REFUND_PENDING",
        is_partial=refund_amount < order_total,
        retry_count=0,
        max_retries=max(1, int(settings.REFUND_MAX_RETRIES)),
        initiated_at=now,
        initiated_by_user_id=user_id,
    )
    db.add(refund)
    db.flush()

    record_order_payment_event(
        db,
        order_id=order.id,
        canteen_id=order.canteen_id,
        payment_id=payment.id if payment else None,
        reservation_id=reservation.id if reservation else None,
        refund_id=refund.id,
        event_type="CUSTOMER_DOUBLE_VERIFIED_AUTO_REFUND",
        source="customer_wallet_portal",
        status_before=prev_status,
        status_after="CANCELLED",
        details={"method": clean_method, "amount": str(refund_amount), "order_total": str(order_total)},
    )

    if clean_method == "wallet":
        refund = process_wallet_refund_for_tx(
            db,
            order=order,
            payment=payment,
            reservation=reservation,
            refund=refund,
            source="customer_double_verified_wallet",
            actor_user_id=user_id,
        )
    else:
        if not refund.original_provider_payment_id:
            refund.status = "REFUND_FAILED"
            refund.failure_reason = "No original Razorpay payment ID available for automatic refund"
            _create_refund_failure_alert(db, order=order, refund=refund, error_message=refund.failure_reason)
        else:
            refund = _attempt_gateway_refund(
                db,
                order=order,
                payment=payment,
                reservation=reservation,
                refund=refund,
                source="customer_double_verified_razorpay",
                actor_user_id=user_id,
            )

    record_audit_log(
        db,
        action="refund.customer_auto_executed",
        entity_type="refund_transaction",
        entity_id=str(refund.id),
        actor_user_id=user_id,
        details={
            "order_number": order.order_number,
            "method": clean_method,
            "amount": str(refund_amount),
            "status": refund.status,
        },
    )
    _notify_customer_refund(db, order=order, refund=refund)
    db.commit()
    db.refresh(refund)
    return refund


def approve_pending_refund(
    db: Session,
    *,
    refund_id: UUID,
    actor_user_id: UUID,
) -> RefundTransaction:
    """Admin-only: approve and execute a REFUND_PENDING request via its chosen method."""
    refund = db.scalar(select(RefundTransaction).where(RefundTransaction.id == refund_id).with_for_update())
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    if refund.status == "REFUNDED":
        return refund
    if refund.status != "REFUND_PENDING":
        raise HTTPException(status_code=409, detail=f"Only REFUND_PENDING requests can be approved (current: {refund.status})")

    order = db.scalar(select(Order).where(Order.id == refund.order_id).with_for_update())
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    payment = db.get(Payment, refund.payment_id) if refund.payment_id else None
    reservation = db.get(StockReservation, refund.reservation_id) if refund.reservation_id else None

    if refund.refund_method == "wallet":
        refund = process_wallet_refund_for_tx(
            db,
            order=order,
            payment=payment,
            reservation=reservation,
            refund=refund,
            source="admin_approved_wallet",
            actor_user_id=actor_user_id,
        )
    else:
        if not refund.original_provider_payment_id:
            refund.status = "REFUND_FAILED"
            refund.failure_reason = "No original Razorpay payment ID available for gateway refund"
            _create_refund_failure_alert(db, order=order, refund=refund, error_message=refund.failure_reason)
        else:
            refund = _attempt_gateway_refund(
                db,
                order=order,
                payment=payment,
                reservation=reservation,
                refund=refund,
                source="admin_approved_razorpay",
                actor_user_id=actor_user_id,
            )

    record_audit_log(
        db,
        action="refund.admin_approved",
        entity_type="refund_transaction",
        entity_id=str(refund.id),
        actor_user_id=actor_user_id,
        details={"refund_reference": refund.refund_reference, "method": refund.refund_method, "status": refund.status},
    )
    _notify_customer_refund(db, order=order, refund=refund)
    db.commit()
    db.refresh(refund)
    return refund


def reject_pending_refund(
    db: Session,
    *,
    refund_id: UUID,
    reason: str,
    actor_user_id: UUID,
) -> RefundTransaction:
    """Admin-only: reject a REFUND_PENDING request with an audited reason."""
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 3:
        raise HTTPException(status_code=400, detail="Please provide a rejection reason")

    refund = db.scalar(select(RefundTransaction).where(RefundTransaction.id == refund_id).with_for_update())
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    if refund.status != "REFUND_PENDING":
        raise HTTPException(status_code=409, detail=f"Only REFUND_PENDING requests can be rejected (current: {refund.status})")

    order = db.scalar(select(Order).where(Order.id == refund.order_id).with_for_update())
    refund.status = "REJECTED"
    refund.failure_reason = f"Rejected by admin: {clean_reason[:240]}"
    refund.next_retry_at = None
    if order is not None:
        record_order_payment_event(
            db,
            order_id=order.id,
            canteen_id=order.canteen_id,
            payment_id=refund.payment_id,
            reservation_id=refund.reservation_id,
            refund_id=refund.id,
            event_type="REFUND_REJECTED",
            source="admin",
            status_before="REFUND_PENDING",
            status_after="REJECTED",
            details={"refund_reference": refund.refund_reference, "reason": clean_reason[:240]},
        )
    record_audit_log(
        db,
        action="refund.admin_rejected",
        entity_type="refund_transaction",
        entity_id=str(refund.id),
        actor_user_id=actor_user_id,
        details={"refund_reference": refund.refund_reference, "reason": clean_reason[:240]},
    )
    db.commit()
    db.refresh(refund)
    return refund


def list_user_refund_transactions(
    db: Session,
    *,
    user_id: UUID,
    limit: int = 100,
) -> list[dict[str, Any]]:
    rows = list(
        db.scalars(
            select(RefundTransaction)
            .join(Order, Order.id == RefundTransaction.order_id)
            .where(Order.customer_id == user_id)
            .order_by(RefundTransaction.created_at.desc())
            .limit(min(200, max(1, limit)))
        ).all()
    )
    order_ids = [r.order_id for r in rows]
    order_map = (
        {o.id: o.order_number for o in db.scalars(select(Order).where(Order.id.in_(order_ids))).all()}
        if order_ids
        else {}
    )
    return [
        {
            "id": str(r.id),
            "refund_reference": r.refund_reference,
            "order_id": str(r.order_id),
            "order_number": order_map.get(r.order_id),
            "refund_method": r.refund_method or r.provider or "razorpay",
            "is_partial": bool(r.is_partial),
            "provider_refund_id": r.provider_refund_id,
            "wallet_transaction_id": str(r.wallet_transaction_id) if r.wallet_transaction_id else None,
            "amount": str(r.amount),
            "currency": r.currency,
            "reason": r.reason,
            "status": r.status,
            "requires_admin_approval": bool(
                r.status == "REFUND_PENDING" and str(r.idempotency_key or "").startswith("user_req:")
            ),
            "failure_reason": r.failure_reason,
            "initiated_at": r.initiated_at.isoformat() if r.initiated_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        }
        for r in rows
    ]


def get_order_reservation_and_refund_summary(db: Session, order_id: UUID) -> dict[str, Any]:
    res = db.scalar(select(StockReservation).where(StockReservation.order_id == order_id))
    refunds = list(
        db.scalars(
            select(RefundTransaction)
            .where(RefundTransaction.order_id == order_id)
            .order_by(RefundTransaction.created_at.desc())
        ).all()
    )
    refund = refunds[0] if refunds else None
    total_refunded = sum(
        (Decimal(str(r.amount)) for r in refunds if r.status in ("REFUND_PENDING", "REFUND_PROCESSING", "REFUNDED", "REFUND_FAILED")),
        Decimal("0.00"),
    ).quantize(Decimal("0.01"))
    can_select = bool(
        refund is not None
        and refund.status in ("REFUND_PENDING", "REFUND_FAILED")
        and not (refund.status == "REFUND_PROCESSING" and refund.provider_refund_id)
    )
    return {
        "reservation_code": res.reservation_code if res else None,
        "reservation_status": res.status if res else None,
        "reservation_expires_at": res.expires_at if res else None,
        "refund_id": str(refund.id) if refund else None,
        "refund_method": refund.refund_method if refund else None,
        "refund_status": refund.status if refund else "NOT_REQUIRED",
        "refund_reference": refund.refund_reference if refund else None,
        "refund_amount": refund.amount if refund else None,
        "total_refunded_amount": total_refunded if refunds else None,
        "refund_reason": refund.reason if refund else None,
        "provider_refund_id": refund.provider_refund_id if refund else None,
        "wallet_transaction_id": str(refund.wallet_transaction_id) if (refund and refund.wallet_transaction_id) else None,
        "can_select_refund_method": can_select,
        "refund_requires_admin_approval": bool(
            refund is not None
            and refund.status == "REFUND_PENDING"
            and str(refund.idempotency_key or "").startswith("user_req:")
        ),
    }


def get_payment_stock_monitoring_dashboard(db: Session, canteen_id: Optional[UUID] = None) -> dict[str, Any]:
    res_q = select(StockReservation.status, func.count(StockReservation.id)).group_by(StockReservation.status)
    pay_q = select(Payment.status, func.count(Payment.id)).group_by(Payment.status)
    ref_q = select(RefundTransaction.status, func.count(RefundTransaction.id)).group_by(RefundTransaction.status)
    ref_method_q = select(RefundTransaction.refund_method, func.count(RefundTransaction.id)).group_by(RefundTransaction.refund_method)
    ord_exc_q = select(func.count(Order.id)).where(Order.status == "PAYMENT_EXCEPTION")
    rel_sum_q = select(func.coalesce(func.sum(InventoryTransaction.quantity_delta), 0)).where(
        InventoryTransaction.transaction_type == "RELEASE"
    )
    if canteen_id is not None:
        res_q = res_q.where(StockReservation.canteen_id == canteen_id)
        pay_q = pay_q.join(Order, Order.id == Payment.order_id).where(Order.canteen_id == canteen_id)
        ref_q = ref_q.where(RefundTransaction.canteen_id == canteen_id)
        ref_method_q = ref_method_q.where(RefundTransaction.canteen_id == canteen_id)
        ord_exc_q = ord_exc_q.where(Order.canteen_id == canteen_id)
        rel_sum_q = rel_sum_q.where(InventoryTransaction.canteen_id == canteen_id)

    res_counts = {str(k): int(v) for k, v in db.execute(res_q).all()}
    pay_counts = {str(k): int(v) for k, v in db.execute(pay_q).all()}
    ref_counts = {str(k): int(v) for k, v in db.execute(ref_q).all()}
    ref_method_counts = {str(k): int(v) for k, v in db.execute(ref_method_q).all()}

    recent_events_q = select(OrderPaymentEvent).order_by(OrderPaymentEvent.created_at.desc()).limit(40)
    recent_inv_q = select(InventoryTransaction).order_by(InventoryTransaction.created_at.desc()).limit(40)
    if canteen_id is not None:
        recent_events_q = recent_events_q.where(OrderPaymentEvent.canteen_id == canteen_id)
        recent_inv_q = recent_inv_q.where(InventoryTransaction.canteen_id == canteen_id)

    return {
        "reservation_ttl_minutes": get_reservation_ttl_minutes(),
        "counts": {
            "active_reservations": res_counts.get("RESERVED", 0) + res_counts.get("PAYMENT_PENDING", 0),
            "pending_payments": pay_counts.get("PENDING", 0),
            "successful_payments": pay_counts.get("CONFIRMED", 0) + pay_counts.get("PAID", 0),
            "failed_payments": pay_counts.get("FAILED", 0),
            "expired_reservations": res_counts.get("EXPIRED", 0),
            "released_reservations": res_counts.get("RELEASED", 0),
            "auto_released_stock_units": int(db.scalar(rel_sum_q) or 0),
            "refund_pending": ref_counts.get("REFUND_PENDING", 0),
            "refund_processing": ref_counts.get("REFUND_PROCESSING", 0),
            "completed_refunds": ref_counts.get("REFUNDED", 0),
            "failed_refunds": ref_counts.get("REFUND_FAILED", 0),
            "wallet_refunds": ref_method_counts.get("wallet", 0),
            "razorpay_refunds": ref_method_counts.get("razorpay", 0),
            "reconciliation_issues": int(db.scalar(ord_exc_q) or 0),
        },
        "recent_events": [
            {
                "id": str(ev.id),
                "order_id": str(ev.order_id),
                "event_type": ev.event_type,
                "source": ev.source,
                "status_before": ev.status_before,
                "status_after": ev.status_after,
                "external_reference": ev.external_reference,
                "details": ev.details_json or {},
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in db.scalars(recent_events_q).all()
        ],
        "recent_inventory_transactions": [
            {
                "id": str(tx.id),
                "food_item_id": str(tx.food_item_id) if tx.food_item_id else None,
                "order_id": str(tx.order_id) if tx.order_id else None,
                "transaction_type": tx.transaction_type,
                "quantity_delta": tx.quantity_delta,
                "stock_before": tx.stock_before,
                "stock_after": tx.stock_after,
                "reserved_before": tx.reserved_before,
                "reserved_after": tx.reserved_after,
                "notes": tx.notes,
                "created_at": tx.created_at.isoformat() if tx.created_at else None,
            }
            for tx in db.scalars(recent_inv_q).all()
        ],
    }


def list_stock_reservations(
    db: Session,
    *,
    canteen_id: Optional[UUID] = None,
    status: Optional[str] = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = (
        select(StockReservation)
        .options(selectinload(StockReservation.items))
        .order_by(StockReservation.created_at.desc())
        .limit(min(250, max(1, limit)))
    )
    if canteen_id is not None:
        stmt = stmt.where(StockReservation.canteen_id == canteen_id)
    if status:
        stmt = stmt.where(StockReservation.status == status)
    rows = db.scalars(stmt).all()
    order_ids = [r.order_id for r in rows]
    order_map = {
        o.id: o.order_number for o in db.scalars(select(Order).where(Order.id.in_(order_ids))).all()
    } if order_ids else {}
    return [
        {
            "id": str(r.id),
            "reservation_code": r.reservation_code,
            "order_id": str(r.order_id),
            "order_number": order_map.get(r.order_id),
            "status": r.status,
            "payment_reference": r.payment_reference,
            "expires_at": r.expires_at.isoformat() if r.expires_at else None,
            "confirmed_at": r.confirmed_at.isoformat() if r.confirmed_at else None,
            "expired_at": r.expired_at.isoformat() if r.expired_at else None,
            "released_at": r.released_at.isoformat() if r.released_at else None,
            "failure_reason": r.failure_reason,
            "items": [
                {
                    "food_item_id": str(i.food_item_id),
                    "item_name": i.item_name,
                    "quantity": i.quantity,
                    "status": i.status,
                }
                for i in r.items
            ],
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def list_refund_transactions(
    db: Session,
    *,
    canteen_id: Optional[UUID] = None,
    status: Optional[str] = None,
    refund_method: Optional[str] = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = (
        select(RefundTransaction)
        .order_by(RefundTransaction.created_at.desc())
        .limit(min(250, max(1, limit)))
    )
    if canteen_id is not None:
        stmt = stmt.where(RefundTransaction.canteen_id == canteen_id)
    if status:
        stmt = stmt.where(RefundTransaction.status == status)
    if refund_method:
        stmt = stmt.where(RefundTransaction.refund_method == refund_method.strip().lower())
    rows = db.scalars(stmt).all()
    order_ids = [r.order_id for r in rows]
    order_map = {
        o.id: o.order_number for o in db.scalars(select(Order).where(Order.id.in_(order_ids))).all()
    } if order_ids else {}
    return [
        {
            "id": str(r.id),
            "refund_reference": r.refund_reference,
            "order_id": str(r.order_id),
            "order_number": order_map.get(r.order_id),
            "user_id": str(r.user_id) if r.user_id else None,
            "provider": r.provider,
            "refund_method": r.refund_method or r.provider or "razorpay",
            "wallet_transaction_id": str(r.wallet_transaction_id) if r.wallet_transaction_id else None,
            "is_partial": bool(r.is_partial),
            "original_provider_payment_id": r.original_provider_payment_id,
            "provider_refund_id": r.provider_refund_id,
            "amount": str(r.amount),
            "currency": r.currency,
            "reason": r.reason,
            "status": r.status,
            "retry_count": r.retry_count,
            "max_retries": r.max_retries,
            "next_retry_at": r.next_retry_at.isoformat() if r.next_retry_at else None,
            "failure_reason": r.failure_reason,
            "initiated_at": r.initiated_at.isoformat() if r.initiated_at else None,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
        }
        for r in rows
    ]


def get_order_payment_timeline(db: Session, order_id: UUID) -> dict[str, Any]:
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    res = db.scalar(
        select(StockReservation)
        .options(selectinload(StockReservation.items))
        .where(StockReservation.order_id == order_id)
    )
    payments = db.scalars(
        select(Payment).where(Payment.order_id == order_id).order_by(Payment.created_at.desc())
    ).all()
    refunds = db.scalars(
        select(RefundTransaction)
        .where(RefundTransaction.order_id == order_id)
        .order_by(RefundTransaction.created_at.desc())
    ).all()
    events = db.scalars(
        select(OrderPaymentEvent)
        .where(OrderPaymentEvent.order_id == order_id)
        .order_by(OrderPaymentEvent.created_at.asc())
    ).all()
    inv_txs = db.scalars(
        select(InventoryTransaction)
        .where(InventoryTransaction.order_id == order_id)
        .order_by(InventoryTransaction.created_at.asc())
    ).all()
    return {
        "order": {
            "id": str(order.id),
            "order_number": order.order_number,
            "status": order.status,
            "payment_status": order.payment_status,
            "total_amount": str(order.total_amount),
            "token_id": order.token_id,
            "created_at": order.created_at.isoformat() if order.created_at else None,
        },
        "reservation": {
            "id": str(res.id),
            "reservation_code": res.reservation_code,
            "status": res.status,
            "payment_reference": res.payment_reference,
            "expires_at": res.expires_at.isoformat() if res.expires_at else None,
            "failure_reason": res.failure_reason,
            "items": [
                {
                    "food_item_id": str(i.food_item_id),
                    "item_name": i.item_name,
                    "quantity": i.quantity,
                    "status": i.status,
                }
                for i in res.items
            ],
        }
        if res
        else None,
        "payments": [
            {
                "id": str(p.id),
                "method": p.method,
                "status": p.status,
                "amount": str(p.amount),
                "provider_order_id": p.provider_order_id,
                "provider_payment_id": p.provider_payment_id,
                "failure_reason": p.failure_reason,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in payments
        ],
        "refunds": [
            {
                "id": str(r.id),
                "refund_reference": r.refund_reference,
                "status": r.status,
                "amount": str(r.amount),
                "provider_refund_id": r.provider_refund_id,
                "reason": r.reason,
                "retry_count": r.retry_count,
                "failure_reason": r.failure_reason,
            }
            for r in refunds
        ],
        "events": [
            {
                "id": str(ev.id),
                "event_type": ev.event_type,
                "source": ev.source,
                "status_before": ev.status_before,
                "status_after": ev.status_after,
                "external_reference": ev.external_reference,
                "details": ev.details_json or {},
                "created_at": ev.created_at.isoformat() if ev.created_at else None,
            }
            for ev in events
        ],
        "inventory_transactions": [
            {
                "id": str(tx.id),
                "food_item_id": str(tx.food_item_id) if tx.food_item_id else None,
                "transaction_type": tx.transaction_type,
                "quantity_delta": tx.quantity_delta,
                "stock_before": tx.stock_before,
                "stock_after": tx.stock_after,
                "reserved_before": tx.reserved_before,
                "reserved_after": tx.reserved_after,
                "notes": tx.notes,
                "created_at": tx.created_at.isoformat() if tx.created_at else None,
            }
            for tx in inv_txs
        ],
    }
