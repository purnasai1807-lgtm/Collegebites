"""Durable offline synchronization & local campus-edge journal reconciliation service."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.order import Order, OrderItem
from app.models.system import LocalTransactionJournal
from app.schemas.operations import DelayReportRequest
from app.services import kitchen_service
from app.services.audit_service import record_audit_log

FORBIDDEN_OFFLINE_RECORD_TYPES = frozenset(
    {
        "payment_confirm",
        "payment_verify",
        "razorpay_verify",
        "counter_payment_collect",
        "pickup_handover",
        "token_issue",
        "qr_issue",
        "receipt_confirm",
    }
)


def _canonical_sha256(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _enforce_canteen(scoped_canteen_id: Optional[UUID], order_canteen_id: UUID) -> None:
    if scoped_canteen_id and order_canteen_id != scoped_canteen_id:
        raise HTTPException(status_code=403, detail="Staff user is not authorized for this canteen")


def _apply_safe_staff_record(
    db: Session,
    *,
    record_type: str,
    payload: dict[str, Any],
    actor_user_id: UUID,
    scoped_canteen_id: Optional[UUID],
) -> tuple[Optional[UUID], Optional[str], dict[str, Any]]:
    """
    Apply a single server-authoritative safe offline staff operation.
    Returns (order_id, cloud_reference, result_summary).
    """
    rtype = record_type.strip().lower()
    if rtype in FORBIDDEN_OFFLINE_RECORD_TYPES or "payment" in rtype or "handover" in rtype:
        raise HTTPException(
            status_code=409,
            detail=f"Record type '{record_type}' cannot be synchronized offline; live server verification is mandatory.",
        )

    if rtype == "kitchen_order_accept":
        oid = UUID(str(payload["order_id"]))
        ord_row = db.get(Order, oid)
        if not ord_row:
            raise HTTPException(status_code=404, detail="Order not found")
        _enforce_canteen(scoped_canteen_id, ord_row.canteen_id)
        if ord_row.status in ("ACCEPTED", "PREPARING", "READY", "COMPLETED"):
            return ord_row.id, ord_row.order_number, {"status": ord_row.status, "idempotent_already_progressed": True}
        out = kitchen_service.accept_order(db, oid, actor_user_id)
        return oid, out.order_number, {"status": out.status}

    if rtype == "kitchen_order_start_prep":
        oid = UUID(str(payload["order_id"]))
        ord_row = db.get(Order, oid)
        if not ord_row:
            raise HTTPException(status_code=404, detail="Order not found")
        _enforce_canteen(scoped_canteen_id, ord_row.canteen_id)
        if ord_row.status in ("PREPARING", "READY", "COMPLETED"):
            return ord_row.id, ord_row.order_number, {"status": ord_row.status, "idempotent_already_progressed": True}
        out = kitchen_service.start_preparing_order(db, oid, actor_user_id)
        return oid, out.order_number, {"status": out.status}

    if rtype == "kitchen_order_mark_ready":
        oid = UUID(str(payload["order_id"]))
        ord_row = db.get(Order, oid)
        if not ord_row:
            raise HTTPException(status_code=404, detail="Order not found")
        _enforce_canteen(scoped_canteen_id, ord_row.canteen_id)
        if ord_row.status in ("READY", "COMPLETED"):
            return ord_row.id, ord_row.order_number, {"status": ord_row.status, "idempotent_already_progressed": True}
        out = kitchen_service.mark_order_ready(db, oid, actor_user_id)
        return oid, out.order_number, {"status": out.status}

    if rtype == "kitchen_qr_ready_scan":
        qr_payload = str(payload["qr_payload"])
        res = kitchen_service.scan_kitchen_qr_mark_ready(
            db,
            qr_payload=qr_payload,
            staff_user_id=actor_user_id,
            scoped_canteen_id=scoped_canteen_id,
        )
        if not res.get("valid") and not res.get("already_ready"):
            raise HTTPException(status_code=409, detail=res.get("message") or "Kitchen QR scan rejected")
        order_dict = res.get("order") or {}
        oid = UUID(str(order_dict["id"])) if order_dict.get("id") else None
        return oid, order_dict.get("order_number"), {"status": order_dict.get("status"), "message": res.get("message")}

    if rtype == "kitchen_item_prep_status":
        item_id = UUID(str(payload["order_item_id"]))
        prep_status = str(payload["prep_status"]).upper()
        oi = db.get(OrderItem, item_id)
        if not oi:
            raise HTTPException(status_code=404, detail="Order item not found")
        ord_row = db.get(Order, oi.order_id)
        if not ord_row:
            raise HTTPException(status_code=404, detail="Order not found")
        _enforce_canteen(scoped_canteen_id, ord_row.canteen_id)
        if ord_row.status in ("COMPLETED", "CANCELLED", "REJECTED"):
            raise HTTPException(
                status_code=409,
                detail=f"Order {ord_row.order_number} is already {ord_row.status}; stale offline item update rejected",
            )
        out = kitchen_service.update_order_item_prep_status(db, item_id, prep_status, actor_user_id)
        return ord_row.id, out.order_number, {"order_item_id": str(item_id), "prep_status": prep_status}

    if rtype == "kitchen_priority_toggle":
        oid = UUID(str(payload["order_id"]))
        is_priority = bool(payload["is_priority"])
        ord_row = db.get(Order, oid)
        if not ord_row:
            raise HTTPException(status_code=404, detail="Order not found")
        _enforce_canteen(scoped_canteen_id, ord_row.canteen_id)
        if ord_row.status in ("COMPLETED", "CANCELLED", "REJECTED"):
            raise HTTPException(
                status_code=409,
                detail=f"Order {ord_row.order_number} is already {ord_row.status}; priority change rejected",
            )
        out = kitchen_service.toggle_order_priority(db, oid, is_priority, actor_user_id)
        return oid, out.order_number, {"is_priority": out.is_priority}

    if rtype == "kitchen_delay_report":
        oid = UUID(str(payload["order_id"]))
        additional_minutes = int(payload.get("additional_minutes", 5))
        reason = str(payload.get("reason") or "Kitchen preparation delay")
        ord_row = db.get(Order, oid)
        if not ord_row:
            raise HTTPException(status_code=404, detail="Order not found")
        _enforce_canteen(scoped_canteen_id, ord_row.canteen_id)
        if ord_row.status in ("COMPLETED", "CANCELLED", "REJECTED"):
            raise HTTPException(
                status_code=409,
                detail=f"Order {ord_row.order_number} is already {ord_row.status}; delay report rejected",
            )
        delay_req = DelayReportRequest(additional_minutes=additional_minutes, reason=reason)
        out = kitchen_service.report_order_delay(db, oid, delay_req, actor_user_id)
        return oid, out.order_number, {"delayed_minutes": out.delayed_minutes}

    raise HTTPException(status_code=400, detail=f"Unsupported offline sync record type: '{record_type}'")


def sync_journal_batch(
    db: Session,
    *,
    authority_id: str,
    entries: list[dict[str, Any]],
    actor_user_id: UUID,
    scoped_canteen_id: Optional[UUID] = None,
) -> dict[str, Any]:
    """
    Idempotently ingest and synchronize a chronologically ordered batch of offline operational records.
    Preserves timestamps, audit logs, and conflict reasons — never silently drops pending records.
    """
    ordered = sorted(
        enumerate(entries),
        key=lambda pair: (str(pair[1].get("client_timestamp") or ""), pair[0]),
    )
    results: list[dict[str, Any]] = []
    synced_count = 0
    duplicate_count = 0
    conflict_count = 0

    for _, raw in ordered:
        local_ref = str(raw["local_reference"]).strip()[:160]
        record_type = str(raw["record_type"]).strip()[:48]
        payload = dict(raw.get("payload") or {})
        if raw.get("client_timestamp"):
            payload["_client_timestamp"] = str(raw["client_timestamp"])
        digest = _canonical_sha256({"record_type": record_type, "payload": payload})
        now = datetime.now(timezone.utc)

        existing = db.scalar(
            select(LocalTransactionJournal).where(
                LocalTransactionJournal.authority_id == authority_id,
                LocalTransactionJournal.local_reference == local_ref,
            )
        )
        if existing:
            duplicate_count += 1
            results.append(
                {
                    "local_reference": local_ref,
                    "record_type": existing.record_type,
                    "status": "already_synced" if existing.status == "synced" else existing.status,
                    "duplicate": True,
                    "cloud_reference": existing.cloud_reference,
                    "conflict_reason": existing.conflict_reason,
                    "synced_at": existing.synced_at.isoformat() if existing.synced_at else None,
                }
            )
            continue

        journal_row = LocalTransactionJournal(
            authority_id=authority_id,
            local_reference=local_ref,
            record_type=record_type,
            status="pending",
            payload_json=payload,
            payload_sha256=digest,
        )
        db.add(journal_row)
        db.flush()

        try:
            order_id, cloud_ref, summary = _apply_safe_staff_record(
                db,
                record_type=record_type,
                payload=payload,
                actor_user_id=actor_user_id,
                scoped_canteen_id=scoped_canteen_id,
            )
            journal_row.status = "synced"
            journal_row.order_id = order_id
            journal_row.cloud_reference = cloud_ref
            journal_row.synced_at = now
            journal_row.conflict_reason = None
            synced_count += 1
            record_audit_log(
                db,
                action="offline_sync.record_synced",
                entity_type="local_transaction_journal",
                entity_id=str(journal_row.id),
                actor_user_id=actor_user_id,
                details={
                    "authority_id": authority_id,
                    "local_reference": local_ref,
                    "record_type": record_type,
                    "cloud_reference": cloud_ref,
                    "client_timestamp": raw.get("client_timestamp"),
                    "summary": summary,
                },
            )
            db.commit()
            results.append(
                {
                    "local_reference": local_ref,
                    "record_type": record_type,
                    "status": "synced",
                    "duplicate": False,
                    "cloud_reference": cloud_ref,
                    "conflict_reason": None,
                    "synced_at": now.isoformat(),
                    "result": summary,
                }
            )
        except HTTPException as exc:
            # Record authoritative conflict durably without discarding the journal entry
            journal_row.status = "conflict"
            journal_row.conflict_reason = str(exc.detail)
            journal_row.synced_at = now
            conflict_count += 1
            record_audit_log(
                db,
                action="offline_sync.record_conflict",
                entity_type="local_transaction_journal",
                entity_id=str(journal_row.id),
                actor_user_id=actor_user_id,
                details={
                    "authority_id": authority_id,
                    "local_reference": local_ref,
                    "record_type": record_type,
                    "status_code": exc.status_code,
                    "conflict_reason": str(exc.detail),
                },
            )
            db.commit()
            results.append(
                {
                    "local_reference": local_ref,
                    "record_type": record_type,
                    "status": "conflict",
                    "duplicate": False,
                    "cloud_reference": None,
                    "conflict_reason": str(exc.detail),
                    "synced_at": now.isoformat(),
                }
            )
        except Exception as exc:
            journal_row.status = "conflict"
            journal_row.conflict_reason = f"Invalid payload or sync error: {str(exc)[:200]}"
            journal_row.synced_at = now
            conflict_count += 1
            db.commit()
            results.append(
                {
                    "local_reference": local_ref,
                    "record_type": record_type,
                    "status": "conflict",
                    "duplicate": False,
                    "cloud_reference": None,
                    "conflict_reason": journal_row.conflict_reason,
                    "synced_at": now.isoformat(),
                }
            )

    return {
        "authority_id": authority_id,
        "processed_count": len(results),
        "synced_count": synced_count,
        "duplicate_count": duplicate_count,
        "conflict_count": conflict_count,
        "server_time": datetime.now(timezone.utc).isoformat(),
        "results": results,
    }


def record_idempotent_direct_mutation(
    db: Session,
    *,
    authority_id: str,
    idempotency_key: Optional[str],
    record_type: str,
    payload: dict[str, Any],
    order_id: Optional[UUID],
    executor: Callable[[], Any],
) -> Any:
    """
    Wrap direct staff mutations when `X-Idempotency-Key` is provided so offline-replayed requests
    cannot execute twice across retries or server restarts.
    """
    if not idempotency_key or not idempotency_key.strip():
        return executor()

    clean_key = idempotency_key.strip()[:160]
    existing = db.scalar(
        select(LocalTransactionJournal).where(
            LocalTransactionJournal.authority_id == authority_id,
            LocalTransactionJournal.local_reference == clean_key,
        )
    )
    if existing and existing.status == "synced":
        if existing.payload_json and "_cached_response" in existing.payload_json:
            return existing.payload_json["_cached_response"]
        if order_id:
            from app.services.order_service import serialize_order

            ord_row = db.get(Order, order_id)
            if ord_row:
                return serialize_order(db, ord_row)

    result = executor()
    now = datetime.now(timezone.utc)
    if not existing:
        stored_payload = dict(payload)
        if isinstance(result, dict):
            stored_payload["_cached_response"] = result
        row = LocalTransactionJournal(
            authority_id=authority_id,
            local_reference=clean_key,
            record_type=record_type,
            status="synced",
            order_id=order_id,
            payload_json=stored_payload,
            payload_sha256=_canonical_sha256(payload),
            synced_at=now,
        )
        db.add(row)
        db.commit()
    return result


def list_journal_entries(
    db: Session,
    *,
    authority_id: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    stmt = select(LocalTransactionJournal).order_by(LocalTransactionJournal.created_at.desc()).limit(max(1, min(limit, 200)))
    if authority_id:
        stmt = stmt.where(LocalTransactionJournal.authority_id == authority_id)
    if status:
        stmt = stmt.where(LocalTransactionJournal.status == status)
    rows = list(db.scalars(stmt).all())
    return [
        {
            "id": str(r.id),
            "authority_id": r.authority_id,
            "local_reference": r.local_reference,
            "cloud_reference": r.cloud_reference,
            "record_type": r.record_type,
            "status": r.status,
            "order_id": str(r.order_id) if r.order_id else None,
            "payment_id": str(r.payment_id) if r.payment_id else None,
            "conflict_reason": r.conflict_reason,
            "synced_at": r.synced_at.isoformat() if r.synced_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
