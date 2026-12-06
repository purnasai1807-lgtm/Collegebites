"""
Central Event-Driven Automation Engine (PostgreSQL Transactional Outbox).

Coordinates the end-to-end CollegeBites order, payment, token, counter, kitchen,
pickup, notification, inventory, and analytics lifecycle using PostgreSQL as the
authoritative durable source of truth (zero Redis requirement for correctness).

Guarantees:
- Transactional emission inside the caller's DB transaction
- Strict DB-enforced event deduplication via unique `event_key`
- Idempotent handler execution (safe across retries and replays)
- Savepoint-isolated failure handling with exponential backoff retries
- Dead-letter queue escalation (`SystemEvent` + `OperationalIncident` + alerts)
- Crash / backend-restart recovery (stale-lock reclamation + due-event drain)
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy import event as sa_event
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.cache import (
    NS_COMMAND_CENTER,
    NS_OWNER_ANALYTICS,
    cache_manager,
    invalidate_board_and_queue,
    invalidate_menu,
    invalidate_reports,
)
from app.core.logging import request_id_ctx
from app.models.campus_ops import AutomationEvent, AutomationGovernanceState
from app.models.college import Counter
from app.models.order import Order, SlotReservation
from app.models.payment import OrderQRCode, Payment, PickupToken, Receipt
from app.models.system import SystemEvent
from app.services.audit_service import record_audit_log
from app.websockets import emit_order_event_sync

logger = logging.getLogger("collegebites.automation_engine")

EventHandler = Callable[[Session, AutomationEvent], dict[str, Any]]

_SENSITIVE_KEY_TOKENS = (
    "secret",
    "password",
    "passwd",
    "token",
    "signature",
    "authorization",
    "api_key",
    "apikey",
    "credential",
    "private_key",
    "cookie",
    "cvv",
)
_SECRET_VALUE_RE = re.compile(
    r"(?i)(bearer\s+[A-Za-z0-9._\-]+|rzp_(?:live|test)_[A-Za-z0-9]+|sk_[A-Za-z0-9]+|postgres(?:ql)?://[^\s]+|redis(?:s)?://[^\s]+)"
)

# Events that MUST execute even when non-essential workflows are paused via kill-switch
ESSENTIAL_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "payment.verified",
        "order.activated",
        "token.generated",
        "counter.assigned",
        "kitchen.dispatched",
        "order.prep_updated",
        "pickup.ready",
        "customer.notification_dispatch",
        "inventory.reserved",
        "inventory.consumed",
        "inventory.released",
        "order.completed",
        "order.cancelled",
        "analytics.updated",
    }
)

EVENT_HANDLERS: dict[str, EventHandler] = {}


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _scrub_error_text(raw: Any) -> str:
    txt = str(raw or "")
    txt = _SECRET_VALUE_RE.sub("[REDACTED]", txt)
    return txt[:1000]


def _scrub_payload(value: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[TRUNCATED]"
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            key_l = str(k).lower()
            # Allow benign display codes like pickup_token_code while scrubbing raw secrets/tokens
            is_benign_token_code = key_l in ("pickup_token", "token_code", "pickup_token_code")
            if not is_benign_token_code and any(tok in key_l for tok in _SENSITIVE_KEY_TOKENS):
                cleaned[str(k)] = "[REDACTED]"
            else:
                cleaned[str(k)] = _scrub_payload(v, depth + 1)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_scrub_payload(item, depth + 1) for item in value[:50]]
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str):
        return _SECRET_VALUE_RE.sub("[REDACTED]", value)[:1000]
    return value


def register_event_handler(event_type: str) -> Callable[[EventHandler], EventHandler]:
    def decorator(fn: EventHandler) -> EventHandler:
        EVENT_HANDLERS[event_type] = fn
        return fn

    return decorator


def compute_retry_delay_seconds(attempt: int) -> int:
    """Exponential backoff: 15s, 30s, 60s, 120s, 240s ... capped at 30 minutes."""
    return min(1800, 15 * (2 ** max(0, int(attempt) - 1)))


def _is_global_automation_enabled(db: Session) -> bool:
    state = db.scalar(select(AutomationGovernanceState).limit(1))
    if state is None:
        return True
    return bool(state.global_automation_enabled)


def _safe_uuid(val: Optional[str]) -> Optional[UUID]:
    if not val:
        return None
    try:
        return UUID(str(val))
    except (ValueError, TypeError):
        return None


def _load_order(db: Session, event: AutomationEvent) -> Optional[Order]:
    oid = _safe_uuid((event.payload_json or {}).get("order_id") or event.aggregate_id)
    if oid is None:
        return None
    return db.get(Order, oid)


def _invalidate_all_analytics(canteen_id: Optional[UUID] = None) -> None:
    invalidate_board_and_queue(canteen_id)
    invalidate_reports(canteen_id)
    cache_manager.invalidate_namespace(NS_OWNER_ANALYTICS)
    cache_manager.invalidate_namespace(NS_COMMAND_CENTER)


# =============================================================================
# 11-STAGE CENTRAL AUTOMATION HANDLERS (STRICTLY IDEMPOTENT)
# =============================================================================


@register_event_handler("payment.verified")
def _handle_payment_verified(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    if order.payment_status != "CONFIRMED":
        return {"skipped": True, "reason": f"payment_status_{order.payment_status}"}
    pid = _safe_uuid((event.payload_json or {}).get("payment_id"))
    payment = db.get(Payment, pid) if pid else None
    _invalidate_all_analytics(order.canteen_id)
    return {
        "verified": True,
        "order_number": order.order_number,
        "payment_status": order.payment_status,
        "payment_id": str(payment.id) if payment else None,
        "amount": str(order.total_amount),
    }


@register_event_handler("order.activated")
def _handle_order_activated(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    if order.payment_status != "CONFIRMED":
        return {"skipped": True, "reason": "unpaid_order_blocked"}

    # Ensure queue estimate history exists (idempotent guard)
    from app.models.enterprise import QueueEstimateHistory
    from app.services.queue_service import record_queue_estimate_for_order

    existing_est = db.scalar(select(QueueEstimateHistory.id).where(QueueEstimateHistory.order_id == order.id))
    estimate_created = False
    if existing_est is None:
        record_queue_estimate_for_order(db, order)
        estimate_created = True

    # Ensure confirmation notification is dispatched (strictly deduplicated via dedup_key)
    token_code = (event.payload_json or {}).get("pickup_token")
    if not token_code:
        tok = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
        token_code = tok.token_code if tok else order.order_number

    from app.services.notification_service import notify_order_confirmed

    notify_order_confirmed(db, order, str(token_code))
    invalidate_board_and_queue(order.canteen_id)
    return {
        "order_number": order.order_number,
        "status": order.status,
        "estimate_created": estimate_created,
        "pickup_token": str(token_code),
    }


@register_event_handler("token.generated")
def _handle_token_generated(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    if order.payment_status != "CONFIRMED":
        return {"skipped": True, "reason": "unpaid_order_blocked"}
    tok = db.scalar(select(PickupToken).where(PickupToken.order_id == order.id))
    qr = db.scalar(select(OrderQRCode).where(OrderQRCode.order_id == order.id))
    invalidate_board_and_queue(order.canteen_id)
    return {
        "order_number": order.order_number,
        "token_code": tok.token_code if tok else None,
        "has_pickup_qr": bool(qr and qr.token_hash),
        "has_kitchen_qr": bool(qr and qr.kitchen_qr_token_hash),
    }


@register_event_handler("counter.assigned")
def _handle_counter_assigned(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None or order.counter_id is None:
        return {"skipped": True, "reason": "order_or_counter_missing"}
    counter = db.get(Counter, order.counter_id)
    active_load = int(
        db.scalar(
            select(func.count(Order.id)).where(
                Order.counter_id == order.counter_id,
                Order.payment_status == "CONFIRMED",
                Order.status.in_(("PAYMENT_CONFIRMED", "PLACED", "ACCEPTED", "PREPARING")),
            )
        )
        or 0
    )
    cap = max(1, int(counter.max_queue_capacity or 25)) if counter else 25
    load_pct = round((active_load / cap) * 100.0, 1)
    warning_sent = False
    if load_pct >= 80.0 and _is_global_automation_enabled(db):
        from app.services.notification_service import create_role_notifications

        hour_bucket = datetime.now(timezone.utc).strftime("%Y%m%d%H")
        created = create_role_notifications(
            db,
            roles=["canteen_manager", "kitchen_staff"],
            canteen_id=order.canteen_id,
            order_id=order.id,
            event_type="counter_high_workload",
            category="queue",
            priority="high",
            title=f"High Counter Load • {counter.name if counter else 'Counter'}",
            message=f"{counter.name if counter else 'Counter'} reached {load_pct:.0f}% capacity ({active_load}/{cap} active orders).",
            event_id_base=f"cnt_load:{order.counter_id}:{hour_bucket}",
            metadata_json={"counter_id": str(order.counter_id), "active_load": active_load, "capacity": cap},
        )
        warning_sent = bool(created)
    invalidate_board_and_queue(order.canteen_id)
    return {
        "order_number": order.order_number,
        "counter_id": str(order.counter_id),
        "counter_code": counter.code if counter else None,
        "active_load": active_load,
        "workload_percent": load_pct,
        "warning_sent": warning_sent,
    }


@register_event_handler("kitchen.dispatched")
def _handle_kitchen_dispatched(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    if order.payment_status != "CONFIRMED":
        return {"skipped": True, "reason": "unpaid_order_blocked"}

    # Ensure kitchen print job exists idempotently (in case a prior inline step failed)
    receipt = db.scalar(select(Receipt).where(Receipt.order_id == order.id))
    payment = db.scalar(
        select(Payment).where(Payment.order_id == order.id, Payment.status == "CONFIRMED").order_by(Payment.confirmed_at.desc())
    )
    print_job_id: Optional[str] = None
    if receipt is not None:
        from app.services.receipt_service import ensure_kitchen_receipt_print_job

        job = ensure_kitchen_receipt_print_job(db, order, receipt, payment=payment)
        print_job_id = str(job.id) if job else None

    invalidate_board_and_queue(order.canteen_id)
    if event.attempts > 0:
        emit_order_event_sync(
            str(order.canteen_id),
            str(order.id),
            "order.placed",
            {"order_number": order.order_number, "status": order.status, "recovered": True},
        )
    return {
        "order_number": order.order_number,
        "status": order.status,
        "kitchen_print_job_id": print_job_id,
    }


@register_event_handler("order.prep_updated")
def _handle_order_prep_updated(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    stage = str((event.payload_json or {}).get("stage") or order.status)
    invalidate_board_and_queue(order.canteen_id)
    if event.attempts > 0:
        emit_order_event_sync(
            str(order.canteen_id),
            str(order.id),
            f"order.{stage.lower()}",
            {"order_number": order.order_number, "status": order.status, "stage": stage, "recovered": True},
        )
    return {"order_number": order.order_number, "status": order.status, "stage": stage}


@register_event_handler("pickup.ready")
def _handle_pickup_ready(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    if order.payment_status != "CONFIRMED":
        return {"skipped": True, "reason": "unpaid_order_blocked"}

    # Idempotent safety net: ensure customer/pickup notifications & queue estimate finalization completed
    from app.services.notification_service import notify_order_ready
    from app.services.queue_service import finalize_queue_estimate_for_order

    notify_order_ready(db, order)
    finalize_queue_estimate_for_order(db, order)
    _invalidate_all_analytics(order.canteen_id)
    if event.attempts > 0:
        emit_order_event_sync(
            str(order.canteen_id),
            str(order.id),
            "order.ready",
            {"order_number": order.order_number, "status": order.status, "recovered": True},
        )
    return {"order_number": order.order_number, "status": order.status, "ready_at": order.ready_at.isoformat() if order.ready_at else None}


@register_event_handler("customer.notification_dispatch")
def _handle_customer_notification_dispatch(db: Session, event: AutomationEvent) -> dict[str, Any]:
    payload = event.payload_json or {}
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    from app.services.notification_service import notify_customer_order_event

    notify_customer_order_event(
        db,
        order,
        event_type=str(payload.get("notification_event_type") or "order_update"),
        title=str(payload.get("title") or f"Order Update • {order.order_number}"),
        message=str(payload.get("message") or f"Status updated to {order.status}."),
        category=str(payload.get("category") or "order"),
        priority=str(payload.get("priority") or "normal"),
        send_external=bool(payload.get("send_external", False)),
        dedup_suffix=payload.get("dedup_suffix"),
    )
    return {"dispatched": True, "order_number": order.order_number}


@register_event_handler("inventory.reserved")
@register_event_handler("inventory.consumed")
@register_event_handler("inventory.released")
def _handle_inventory_lifecycle(db: Session, event: AutomationEvent) -> dict[str, Any]:
    canteen_id = event.canteen_id or _safe_uuid((event.payload_json or {}).get("canteen_id"))
    if canteen_id:
        invalidate_menu(canteen_id)
        invalidate_reports(canteen_id)
    cache_manager.invalidate_namespace(NS_OWNER_ANALYTICS)
    cache_manager.invalidate_namespace(NS_COMMAND_CENTER)
    return {
        "event_type": event.event_type,
        "canteen_id": str(canteen_id) if canteen_id else None,
        "caches_invalidated": True,
    }


@register_event_handler("order.completed")
def _handle_order_completed(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    if order is None:
        return {"skipped": True, "reason": "order_not_found"}
    resv = db.scalar(select(SlotReservation).where(SlotReservation.order_id == order.id))
    if resv and resv.status == "reserved":
        resv.status = "fulfilled"
    from app.services.notification_service import notify_order_completed

    notify_order_completed(db, order)
    _invalidate_all_analytics(order.canteen_id)
    return {
        "order_number": order.order_number,
        "status": order.status,
        "completed_at": order.completed_at.isoformat() if order.completed_at else None,
    }


@register_event_handler("order.cancelled")
def _handle_order_cancelled(db: Session, event: AutomationEvent) -> dict[str, Any]:
    order = _load_order(db, event)
    canteen_id = order.canteen_id if order else event.canteen_id
    _invalidate_all_analytics(canteen_id)
    return {
        "order_number": order.order_number if order else event.aggregate_id,
        "status": order.status if order else "CANCELLED",
        "caches_invalidated": True,
    }


@register_event_handler("analytics.updated")
def _handle_analytics_updated(db: Session, event: AutomationEvent) -> dict[str, Any]:
    canteen_id = event.canteen_id or _safe_uuid((event.payload_json or {}).get("canteen_id"))
    _invalidate_all_analytics(canteen_id)
    return {
        "canteen_id": str(canteen_id) if canteen_id else None,
        "reason": (event.payload_json or {}).get("reason", "lifecycle_update"),
        "invalidated": True,
    }


# =============================================================================
# TRANSACTIONAL OUTBOX EMISSION, PROCESSING, RETRY & RECOVERY
# =============================================================================


def serialize_event(ev: AutomationEvent) -> dict[str, Any]:
    return {
        "id": str(ev.id),
        "event_key": ev.event_key,
        "event_type": ev.event_type,
        "aggregate_type": ev.aggregate_type,
        "aggregate_id": ev.aggregate_id,
        "canteen_id": str(ev.canteen_id) if ev.canteen_id else None,
        "correlation_id": ev.correlation_id,
        "causation_event_id": str(ev.causation_event_id) if ev.causation_event_id else None,
        "payload": ev.payload_json or {},
        "is_essential": bool(ev.is_essential),
        "status": ev.status,
        "attempts": int(ev.attempts or 0),
        "max_attempts": int(ev.max_attempts or 5),
        "next_retry_at": ev.next_retry_at.isoformat() if ev.next_retry_at else None,
        "locked_at": ev.locked_at.isoformat() if ev.locked_at else None,
        "locked_by": ev.locked_by,
        "processed_at": ev.processed_at.isoformat() if ev.processed_at else None,
        "result": ev.result_json,
        "last_error": ev.last_error,
        "created_at": ev.created_at.isoformat() if ev.created_at else None,
        "updated_at": ev.updated_at.isoformat() if ev.updated_at else None,
    }


def emit_event(
    db: Session,
    *,
    event_type: str,
    event_key: str,
    aggregate_type: str,
    aggregate_id: str,
    canteen_id: Optional[UUID] = None,
    payload: Optional[dict[str, Any]] = None,
    correlation_id: Optional[str] = None,
    causation_event_id: Optional[UUID] = None,
    max_attempts: int = 5,
    is_essential: Optional[bool] = None,
    auto_dispatch: bool = True,
) -> tuple[AutomationEvent, bool]:
    """
    Transactionally enqueue a deduplicated automation event inside the caller's DB session.

    Returns `(event, created)`. Duplicate `event_key` returns `(existing_event, False)`
    without rolling back the enclosing transaction.
    """
    clean_key = event_key.strip()[:180]
    existing = db.scalar(select(AutomationEvent).where(AutomationEvent.event_key == clean_key))
    if existing is not None:
        return existing, False

    corr = (correlation_id or request_id_ctx.get() or "").strip()[:64] or None
    essential_flag = (event_type in ESSENTIAL_EVENT_TYPES) if is_essential is None else bool(is_essential)
    clean_payload = _scrub_payload(payload or {})

    ev = AutomationEvent(
        event_key=clean_key,
        event_type=event_type[:64],
        aggregate_type=aggregate_type[:48],
        aggregate_id=str(aggregate_id)[:64],
        canteen_id=canteen_id,
        correlation_id=corr,
        causation_event_id=causation_event_id,
        payload_json=clean_payload if isinstance(clean_payload, dict) else {"value": clean_payload},
        is_essential=essential_flag,
        status="pending",
        attempts=0,
        max_attempts=max(1, min(10, int(max_attempts))),
    )
    try:
        with db.begin_nested():
            db.add(ev)
            db.flush()
    except IntegrityError:
        existing_after = db.scalar(select(AutomationEvent).where(AutomationEvent.event_key == clean_key))
        if existing_after is not None:
            return existing_after, False
        raise

    if auto_dispatch and not db.info.get("_in_automation_engine"):
        queue = db.info.setdefault("_pending_automation_event_ids", [])
        queue.append(ev.id)
    return ev, True


def _record_dead_letter_escalation(db: Session, ev: AutomationEvent) -> None:
    """Persist dead-letter visibility into SystemEvent, OperationalIncident, and manager alerts."""
    try:
        with db.begin_nested():
            db.add(
                SystemEvent(
                    event_source="automation_engine",
                    event_code="automation_event_dead_letter",
                    severity="critical",
                    message=f"Automation event '{ev.event_type}' ({ev.event_key}) moved to dead_letter after {ev.attempts} attempts: {(ev.last_error or '')[:240]}",
                    payload={
                        "event_id": str(ev.id),
                        "event_type": ev.event_type,
                        "aggregate_type": ev.aggregate_type,
                        "aggregate_id": ev.aggregate_id,
                        "attempts": ev.attempts,
                    },
                )
            )
            db.flush()
    except Exception:
        logger.debug("Dead-letter SystemEvent write skipped for %s", ev.id)

    try:
        from app.services.command_center_service import record_auto_incident

        record_auto_incident(
            db,
            canteen_id=ev.canteen_id,
            category="automation_failure",
            severity="high",
            title=f"Automation Event Failed • {ev.event_type}",
            description=f"Event {ev.event_key} exhausted {ev.attempts} retries and requires recovery. Error: {(ev.last_error or 'unknown')[:250]}",
            evidence={
                "event_id": str(ev.id),
                "event_key": ev.event_key,
                "event_type": ev.event_type,
                "aggregate_type": ev.aggregate_type,
                "aggregate_id": ev.aggregate_id,
                "attempts": ev.attempts,
                "last_error": (ev.last_error or "")[:300],
            },
            related_entity_type="automation_event",
            related_entity_id=str(ev.id),
            dedupe_minutes=60,
        )
    except Exception:
        logger.debug("Dead-letter incident escalation skipped for %s", ev.id)

    try:
        from app.services.notification_service import create_role_notifications

        create_role_notifications(
            db,
            roles=["college_admin", "canteen_manager"],
            canteen_id=ev.canteen_id,
            event_type="automation_event_dead_letter",
            category="system",
            priority="critical",
            title=f"Automation Recovery Needed • {ev.event_type}",
            message=f"Workflow event {ev.event_type} for {ev.aggregate_type}:{ev.aggregate_id} failed after {ev.attempts} attempts.",
            event_id_base=f"auto_dlq:{ev.id}",
            metadata_json={"event_id": str(ev.id), "event_type": ev.event_type},
        )
    except Exception:
        logger.debug("Dead-letter manager alert skipped for %s", ev.id)


def process_event(
    db: Session,
    event_id: UUID,
    *,
    worker_id: str = "api",
    force_retry: bool = False,
) -> dict[str, Any]:
    """
    Claim and process a single AutomationEvent idempotently with savepoint isolation,
    exponential retry scheduling, and dead-letter escalation.
    """
    prev_in_engine = bool(db.info.get("_in_automation_engine"))
    db.info["_in_automation_engine"] = True
    try:
        return _process_event_inner(db, event_id, worker_id=worker_id, force_retry=force_retry)
    finally:
        if not prev_in_engine:
            db.info.pop("_in_automation_engine", None)


def _process_event_inner(
    db: Session,
    event_id: UUID,
    *,
    worker_id: str = "api",
    force_retry: bool = False,
) -> dict[str, Any]:
    ev = db.scalar(select(AutomationEvent).where(AutomationEvent.id == event_id).with_for_update())
    if ev is None:
        raise HTTPException(status_code=404, detail="Automation event not found")

    if ev.status == "processed" and not force_retry:
        return {"already_processed": True, **serialize_event(ev)}

    now = datetime.now(timezone.utc)
    if not ev.is_essential and not _is_global_automation_enabled(db):
        ev.status = "skipped_override"
        ev.locked_at = None
        ev.locked_by = None
        ev.result_json = {"skipped_reason": "global_automation_disabled"}
        db.commit()
        db.refresh(ev)
        return serialize_event(ev)

    handler = EVENT_HANDLERS.get(ev.event_type)
    ev.status = "processing"
    ev.locked_at = now
    ev.locked_by = worker_id[:80]
    db.flush()

    if handler is None:
        ev.attempts = int(ev.attempts or 0) + 1
        ev.status = "processed"
        ev.processed_at = now
        ev.locked_at = None
        ev.locked_by = None
        ev.result_json = {"acknowledged": True, "unhandled_event_type": ev.event_type}
        ev.last_error = None
        db.commit()
        db.refresh(ev)
        return serialize_event(ev)

    try:
        with db.begin_nested():
            res = handler(db, ev)
        ev.attempts = int(ev.attempts or 0) + 1
        ev.status = "processed"
        ev.processed_at = datetime.now(timezone.utc)
        ev.locked_at = None
        ev.locked_by = None
        ev.next_retry_at = None
        ev.result_json = _scrub_payload(res if isinstance(res, dict) else {"result": res})
        ev.last_error = None
        db.commit()
        db.refresh(ev)
        return serialize_event(ev)
    except Exception as exc:
        ev.attempts = int(ev.attempts or 0) + 1
        ev.locked_at = None
        ev.locked_by = None
        ev.last_error = _scrub_error_text(f"{type(exc).__name__}: {exc}")
        if ev.attempts < int(ev.max_attempts or 5):
            delay = compute_retry_delay_seconds(ev.attempts)
            ev.status = "retry_scheduled"
            ev.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
        else:
            ev.status = "dead_letter"
            ev.next_retry_at = None
            _record_dead_letter_escalation(db, ev)
        db.commit()
        db.refresh(ev)
        return serialize_event(ev)


def recover_and_process_events(
    db: Session,
    *,
    limit: int = 25,
    stale_lock_seconds: int = 120,
    worker_id: str = "recovery",
    include_retry_due: bool = True,
    prune_processed_days: Optional[int] = 30,
) -> dict[str, Any]:
    """
    Crash / restart recovery & bounded due-event drain:
    1. Reclaims stuck `processing` rows whose lock expired (e.g. after restart/timeout).
    2. Claims up to `limit` pending / due retry events using SKIP LOCKED on PostgreSQL.
    3. Optionally prunes old `processed` events to keep Neon Free storage lean.
    """
    now = datetime.now(timezone.utc)
    stale_cutoff = now - timedelta(seconds=max(10, int(stale_lock_seconds)))

    reclaim_res = db.execute(
        update(AutomationEvent)
        .where(
            AutomationEvent.status == "processing",
            or_(AutomationEvent.locked_at.is_(None), AutomationEvent.locked_at < stale_cutoff),
        )
        .values(status="retry_scheduled", next_retry_at=now, locked_at=None, locked_by=None)
    )
    recovered_stale = int(reclaim_res.rowcount or 0)
    db.commit()

    due_filters = [AutomationEvent.status == "pending"]
    if include_retry_due:
        due_filters.append(
            (AutomationEvent.status == "retry_scheduled")
            & or_(AutomationEvent.next_retry_at.is_(None), AutomationEvent.next_retry_at <= now)
        )

    stmt = (
        select(AutomationEvent.id)
        .where(or_(*due_filters))
        .order_by(AutomationEvent.created_at.asc())
        .limit(max(1, min(100, int(limit))))
    )
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    due_ids = list(db.scalars(stmt).all())
    db.commit()  # release select lock before per-event atomic processing

    counts = {
        "processed": 0,
        "retry_scheduled": 0,
        "dead_letter": 0,
        "skipped_override": 0,
    }
    for eid in due_ids:
        res = process_event(db, eid, worker_id=worker_id)
        st = res.get("status")
        if st in counts:
            counts[st] += 1

    pruned = 0
    if prune_processed_days is not None and prune_processed_days > 0:
        prune_cutoff = now - timedelta(days=int(prune_processed_days))
        del_res = db.execute(
            delete(AutomationEvent).where(
                AutomationEvent.status == "processed",
                AutomationEvent.processed_at.is_not(None),
                AutomationEvent.processed_at < prune_cutoff,
            )
        )
        pruned = int(del_res.rowcount or 0)
        if pruned > 0:
            db.commit()

    return {
        "recovered_stale_locks": recovered_stale,
        "claimed_count": len(due_ids),
        "processed_count": counts["processed"],
        "retry_scheduled_count": counts["retry_scheduled"],
        "dead_letter_count": counts["dead_letter"],
        "skipped_override_count": counts["skipped_override"],
        "pruned_old_events": pruned,
        "executed_at": now.isoformat(),
    }


def retry_event_manual(
    db: Session,
    event_id: UUID,
    *,
    actor_user_id: UUID,
) -> dict[str, Any]:
    """Admin/Manager recovery action to retry a dead-letter, failed, or skipped automation event."""
    ev = db.scalar(select(AutomationEvent).where(AutomationEvent.id == event_id).with_for_update())
    if ev is None:
        raise HTTPException(status_code=404, detail="Automation event not found")
    if ev.status == "processed":
        raise HTTPException(status_code=409, detail="Automation event is already processed")

    if int(ev.attempts or 0) >= int(ev.max_attempts or 5):
        ev.max_attempts = int(ev.attempts or 0) + 1
    ev.status = "pending"
    ev.next_retry_at = None
    ev.locked_at = None
    ev.locked_by = None
    record_audit_log(
        db,
        action="automation.event_manual_retry",
        entity_type="automation_event",
        entity_id=str(ev.id),
        actor_user_id=actor_user_id,
        details={"event_key": ev.event_key, "event_type": ev.event_type, "prior_attempts": ev.attempts},
    )
    db.commit()
    return process_event(db, event_id, worker_id=f"manual:{actor_user_id}", force_retry=True)


def list_events(
    db: Session,
    *,
    status_filter: Optional[str] = None,
    event_type: Optional[str] = None,
    aggregate_id: Optional[str] = None,
    canteen_id: Optional[UUID] = None,
    limit: int = 80,
    offset: int = 0,
) -> list[dict[str, Any]]:
    stmt = select(AutomationEvent).order_by(AutomationEvent.created_at.desc())
    if status_filter:
        stmt = stmt.where(AutomationEvent.status == status_filter)
    if event_type:
        stmt = stmt.where(AutomationEvent.event_type == event_type)
    if aggregate_id:
        stmt = stmt.where(AutomationEvent.aggregate_id == aggregate_id)
    if canteen_id:
        stmt = stmt.where(AutomationEvent.canteen_id == canteen_id)
    stmt = stmt.offset(max(0, offset)).limit(max(1, min(limit, 200)))
    return [serialize_event(ev) for ev in db.scalars(stmt).all()]


def get_event_metrics(db: Session, *, canteen_id: Optional[UUID] = None) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    since_24h = now - timedelta(hours=24)

    status_stmt = select(AutomationEvent.status, func.count(AutomationEvent.id)).group_by(AutomationEvent.status)
    type_stmt = (
        select(AutomationEvent.event_type, func.count(AutomationEvent.id))
        .where(AutomationEvent.created_at >= since_24h)
        .group_by(AutomationEvent.event_type)
    )
    oldest_stmt = select(func.min(AutomationEvent.created_at)).where(
        AutomationEvent.status.in_(("pending", "retry_scheduled"))
    )
    fail_stmt = (
        select(AutomationEvent)
        .where(AutomationEvent.status.in_(("retry_scheduled", "dead_letter")))
        .order_by(AutomationEvent.updated_at.desc())
        .limit(10)
    )
    if canteen_id:
        status_stmt = status_stmt.where(AutomationEvent.canteen_id == canteen_id)
        type_stmt = type_stmt.where(AutomationEvent.canteen_id == canteen_id)
        oldest_stmt = oldest_stmt.where(AutomationEvent.canteen_id == canteen_id)
        fail_stmt = fail_stmt.where(AutomationEvent.canteen_id == canteen_id)

    by_status = {str(st): int(cnt or 0) for st, cnt in db.execute(status_stmt).all()}
    by_type_24h = {str(et): int(cnt or 0) for et, cnt in db.execute(type_stmt).all()}
    oldest_pending = _as_utc(db.scalar(oldest_stmt))
    oldest_age_sec = max(0, int((now - oldest_pending).total_seconds())) if oldest_pending else 0
    recent_failures = [serialize_event(ev) for ev in db.scalars(fail_stmt).all()]

    return {
        "total_events": sum(by_status.values()),
        "pending_count": by_status.get("pending", 0),
        "processing_count": by_status.get("processing", 0),
        "processed_count": by_status.get("processed", 0),
        "retry_scheduled_count": by_status.get("retry_scheduled", 0),
        "dead_letter_count": by_status.get("dead_letter", 0),
        "skipped_override_count": by_status.get("skipped_override", 0),
        "oldest_pending_age_seconds": oldest_age_sec,
        "by_status": by_status,
        "by_event_type_24h": by_type_24h,
        "registered_event_types": sorted(EVENT_HANDLERS.keys()),
        "recent_failures": recent_failures,
        "generated_at": now.isoformat(),
    }


# =============================================================================
# POST-COMMIT AUTO-DISPATCH HOOKS (SAFE FOR POSTGRESQL, SQLITE & PYTEST)
# =============================================================================


@sa_event.listens_for(Session, "after_rollback")
def _clear_pending_automation_events_on_rollback(session: Session) -> None:
    if session.in_nested_transaction():
        return
    session.info.pop("_pending_automation_event_ids", None)


@sa_event.listens_for(Session, "after_commit")
def _dispatch_pending_automation_events_after_commit(session: Session) -> None:
    if session.in_nested_transaction():
        return
    pending_ids: list[UUID] = session.info.pop("_pending_automation_event_ids", None) or []
    if not pending_ids or session.info.get("_in_automation_engine"):
        return
    try:
        bind = session.get_bind()
    except Exception:
        return
    if bind is None:
        return

    worker_session = Session(bind=bind, autocommit=False, autoflush=False, expire_on_commit=False)
    worker_session.info["_in_automation_engine"] = True
    try:
        for eid in pending_ids[:25]:
            try:
                process_event(worker_session, eid, worker_id="inline_outbox")
            except Exception as exc:
                logger.warning("Post-commit automation event %s dispatch deferred to recovery: %s", eid, exc)
                try:
                    worker_session.rollback()
                except Exception:
                    pass
    finally:
        worker_session.close()
