"""Controller layer mapping HTTP requests to Custom Dynamic UPI QR services."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.payments.core.repository import (
    get_payment_by_id,
    list_audit_logs,
    list_payments_filtered,
    list_reconciliations,
    list_refunds,
    list_settlements,
    list_webhook_events,
)
from app.payments.custom_qr.configuration import evaluate_custom_qr_configuration
from app.payments.custom_qr.errors import CustomQRError
from app.payments.custom_qr.reconciliation import (
    reconcile_single_payment,
    run_batch_reconciliation,
    sync_settlements,
)
from app.payments.custom_qr.refund import initiate_custom_qr_refund
from app.payments.custom_qr.service import (
    cancel_open_payment,
    checkout_with_custom_qr,
    get_admin_analytics_summary,
    get_payment_for_order_number,
    regenerate_qr_for_order,
    run_provider_connection_probe,
    serialize_custom_qr_payment,
    verify_and_sync_payment_status,
)
from app.payments.custom_qr.webhook import process_custom_qr_webhook
from app.payments.validators.custom_qr_validators import (
    CustomQRCheckoutRequest,
    CustomQRReconcileBatchRequest,
    CustomQRRefundRequest,
    CustomQRSettlementSyncRequest,
)


def _to_http(exc: CustomQRError) -> HTTPException:
    return HTTPException(
        status_code=exc.http_status,
        detail={"code": exc.code, "message": exc.message, "retryable": exc.retryable},
    )


def handle_get_config() -> dict:
    return evaluate_custom_qr_configuration().to_public_dict()


def handle_checkout(
    db: Session,
    payload: CustomQRCheckoutRequest,
    *,
    user_id: Optional[UUID],
    guest_session_id: Optional[str],
    ip_address: Optional[str],
) -> dict:
    try:
        return checkout_with_custom_qr(
            db,
            canteen_id=payload.canteen_id,
            user_id=user_id,
            guest_session_id=guest_session_id,
            guest_name=payload.guest_name,
            guest_phone=payload.guest_phone,
            guest_email=payload.guest_email,
            order_type=payload.order_type,
            notes=payload.notes,
            idempotency_key=payload.idempotency_key,
            accepted_policy=payload.accepted_policy,
            use_cart=payload.use_cart,
            direct_items=[it.model_dump() for it in payload.direct_items] if payload.direct_items else None,
            ip_address=ip_address,
        )
    except CustomQRError as exc:
        raise _to_http(exc) from exc


def handle_get_by_order_number(
    db: Session,
    order_number: str,
    *,
    user_id: Optional[UUID],
    is_staff: bool,
    staff_canteen_id: Optional[UUID],
    guest_access_token: Optional[str],
) -> dict:
    return get_payment_for_order_number(
        db,
        order_number=order_number,
        user_id=user_id,
        is_staff=is_staff,
        staff_canteen_id=staff_canteen_id,
        guest_access_token=guest_access_token,
    )


def handle_verify_status(
    db: Session,
    order_id: UUID,
    *,
    user_id: Optional[UUID],
    is_staff: bool,
    staff_canteen_id: Optional[UUID],
    guest_access_token: Optional[str],
    ip_address: Optional[str],
) -> dict:
    try:
        return verify_and_sync_payment_status(
            db,
            order_id=order_id,
            user_id=user_id,
            is_staff=is_staff,
            staff_canteen_id=staff_canteen_id,
            guest_access_token=guest_access_token,
            ip_address=ip_address,
        )
    except CustomQRError as exc:
        raise _to_http(exc) from exc


def handle_regenerate_qr(
    db: Session,
    order_id: UUID,
    *,
    user_id: Optional[UUID],
    is_staff: bool,
    staff_canteen_id: Optional[UUID],
    guest_access_token: Optional[str],
    ip_address: Optional[str],
) -> dict:
    try:
        return regenerate_qr_for_order(
            db,
            order_id=order_id,
            user_id=user_id,
            is_staff=is_staff,
            staff_canteen_id=staff_canteen_id,
            guest_access_token=guest_access_token,
            ip_address=ip_address,
        )
    except CustomQRError as exc:
        raise _to_http(exc) from exc


def handle_cancel_payment(
    db: Session,
    order_id: UUID,
    *,
    user_id: Optional[UUID],
    is_staff: bool,
    guest_access_token: Optional[str],
    ip_address: Optional[str],
) -> dict:
    try:
        return cancel_open_payment(
            db,
            order_id=order_id,
            user_id=user_id,
            is_staff=is_staff,
            guest_access_token=guest_access_token,
            ip_address=ip_address,
        )
    except CustomQRError as exc:
        raise _to_http(exc) from exc


def handle_webhook(db: Session, *, raw_body: bytes, headers: dict[str, str], request_ip: Optional[str]) -> dict:
    try:
        return process_custom_qr_webhook(db, raw_body=raw_body, headers=headers, request_ip=request_ip)
    except CustomQRError as exc:
        raise _to_http(exc) from exc


def handle_staff_lookup(
    db: Session,
    *,
    canteen_id: Optional[UUID],
    status: Optional[str],
    search: Optional[str],
    limit: int,
    offset: int = 0,
) -> list[dict]:
    rows = list_payments_filtered(db, canteen_id=canteen_id, status=status, search=search, limit=limit, offset=offset)
    return [serialize_custom_qr_payment(db, r, include_attempts=False) for r in rows]


def handle_admin_summary(db: Session, *, canteen_id: Optional[UUID]) -> dict:
    return get_admin_analytics_summary(db, canteen_id=canteen_id)


def handle_admin_connection_probe() -> dict:
    return run_provider_connection_probe()


def handle_admin_webhooks(db: Session, *, processing_status: Optional[str], limit: int) -> list[dict]:
    rows = list_webhook_events(db, processing_status=processing_status, limit=limit)
    return [
        {
            "id": str(r.id),
            "provider_name": r.provider_name,
            "event_id": r.event_id,
            "event_type": r.event_type,
            "custom_qr_payment_id": str(r.custom_qr_payment_id) if r.custom_qr_payment_id else None,
            "merchant_reference": r.merchant_reference,
            "provider_transaction_reference": r.provider_transaction_reference,
            "signature_header_present": r.signature_header_present,
            "signature_verified": r.signature_verified,
            "replay_check_passed": r.replay_check_passed,
            "processed": r.processed,
            "processing_status": r.processing_status,
            "processing_error": r.processing_error,
            "request_ip": r.request_ip,
            "received_at": r.received_at.isoformat() if r.received_at else None,
            "processed_at": r.processed_at.isoformat() if r.processed_at else None,
        }
        for r in rows
    ]


def handle_admin_reconcile_batch(db: Session, payload: CustomQRReconcileBatchRequest, *, actor_user_id: UUID) -> dict:
    return run_batch_reconciliation(db, canteen_id=payload.canteen_id, actor_user_id=actor_user_id, limit=payload.limit)


def handle_admin_reconcile_one(db: Session, payment_id: UUID, *, actor_user_id: UUID) -> dict:
    pay = get_payment_by_id(db, payment_id, for_update=True)
    if not pay:
        raise HTTPException(status_code=404, detail="Custom QR payment not found.")
    rec = reconcile_single_payment(db, payment=pay, actor_user_id=actor_user_id)
    db.commit()
    return {
        "id": str(rec.id),
        "custom_qr_payment_id": str(rec.custom_qr_payment_id),
        "order_id": str(rec.order_id),
        "expected_amount": f"{rec.expected_amount:.2f}",
        "provider_amount": f"{rec.provider_amount:.2f}",
        "discrepancy_amount": f"{rec.discrepancy_amount:.2f}",
        "currency": rec.currency,
        "status": rec.status,
        "discrepancy_type": rec.discrepancy_type,
        "provider_status": rec.provider_status,
        "provider_transaction_reference": rec.provider_transaction_reference,
        "notes": rec.notes,
        "reconciled_at": rec.reconciled_at.isoformat() if rec.reconciled_at else None,
    }


def handle_admin_list_reconciliations(db: Session, *, status: Optional[str], limit: int) -> list[dict]:
    rows = list_reconciliations(db, status=status, limit=limit)
    return [
        {
            "id": str(r.id),
            "custom_qr_payment_id": str(r.custom_qr_payment_id),
            "order_id": str(r.order_id),
            "expected_amount": f"{r.expected_amount:.2f}",
            "provider_amount": f"{r.provider_amount:.2f}",
            "settled_amount": f"{r.settled_amount:.2f}",
            "discrepancy_amount": f"{r.discrepancy_amount:.2f}",
            "currency": r.currency,
            "status": r.status,
            "discrepancy_type": r.discrepancy_type,
            "provider_status": r.provider_status,
            "provider_transaction_reference": r.provider_transaction_reference,
            "notes": r.notes,
            "reconciled_at": r.reconciled_at.isoformat() if r.reconciled_at else None,
        }
        for r in rows
    ]


def handle_admin_initiate_refund(
    db: Session,
    payment_id: UUID,
    payload: CustomQRRefundRequest,
    *,
    actor_user_id: UUID,
    actor_role: Optional[str],
) -> dict:
    try:
        ref = initiate_custom_qr_refund(
            db,
            payment_id=payment_id,
            amount=payload.amount,
            reason=payload.reason,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
        )
        return {
            "id": str(ref.id),
            "custom_qr_payment_id": str(ref.custom_qr_payment_id),
            "order_id": str(ref.order_id),
            "refund_reference": ref.refund_reference,
            "provider_refund_reference": ref.provider_refund_reference,
            "amount": f"{ref.amount:.2f}",
            "currency": ref.currency,
            "reason": ref.reason,
            "status": ref.status,
            "failure_reason": ref.failure_reason,
            "completed_at": ref.completed_at.isoformat() if ref.completed_at else None,
            "created_at": ref.created_at.isoformat() if ref.created_at else None,
        }
    except CustomQRError as exc:
        raise _to_http(exc) from exc


def handle_admin_list_refunds(db: Session, *, payment_id: Optional[UUID], limit: int) -> list[dict]:
    rows = list_refunds(db, payment_id=payment_id, limit=limit)
    return [
        {
            "id": str(r.id),
            "custom_qr_payment_id": str(r.custom_qr_payment_id),
            "order_id": str(r.order_id),
            "refund_reference": r.refund_reference,
            "provider_refund_reference": r.provider_refund_reference,
            "amount": f"{r.amount:.2f}",
            "currency": r.currency,
            "reason": r.reason,
            "status": r.status,
            "failure_reason": r.failure_reason,
            "completed_at": r.completed_at.isoformat() if r.completed_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]


def handle_admin_list_settlements(db: Session, *, limit: int) -> list[dict]:
    rows = list_settlements(db, limit=limit)
    return [
        {
            "id": str(r.id),
            "provider_name": r.provider_name,
            "settlement_reference": r.settlement_reference,
            "settlement_date": r.settlement_date.isoformat(),
            "gross_amount": f"{r.gross_amount:.2f}",
            "fee_amount": f"{r.fee_amount:.2f}",
            "tax_amount": f"{r.tax_amount:.2f}",
            "net_amount": f"{r.net_amount:.2f}",
            "currency": r.currency,
            "transaction_count": r.transaction_count,
            "status": r.status,
            "utr_reference": r.utr_reference,
        }
        for r in rows
    ]


def handle_admin_sync_settlements(db: Session, payload: CustomQRSettlementSyncRequest) -> list[dict]:
    try:
        rows = sync_settlements(db, start_date=payload.start_date, end_date=payload.end_date)
        return [
            {
                "id": str(r.id),
                "settlement_reference": r.settlement_reference,
                "settlement_date": r.settlement_date.isoformat(),
                "net_amount": f"{r.net_amount:.2f}",
                "status": r.status,
            }
            for r in rows
        ]
    except CustomQRError as exc:
        raise _to_http(exc) from exc


def handle_admin_list_audit_logs(db: Session, *, payment_id: Optional[UUID], limit: int) -> list[dict]:
    rows = list_audit_logs(db, payment_id=payment_id, limit=limit)
    return [
        {
            "id": str(r.id),
            "custom_qr_payment_id": str(r.custom_qr_payment_id) if r.custom_qr_payment_id else None,
            "order_id": str(r.order_id) if r.order_id else None,
            "actor_role": r.actor_role,
            "action": r.action,
            "previous_status": r.previous_status,
            "new_status": r.new_status,
            "ip_address": r.ip_address,
            "details_sanitized": r.details_sanitized,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]

