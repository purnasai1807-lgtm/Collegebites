"""Dedicated webhook verification, replay protection & idempotent processing for /api/webhooks/custom-qr."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.core.logging import scrub_sensitive_data
from app.models.custom_qr import CustomQRWebhookEvent
from app.payments.core.audit import record_custom_qr_audit
from app.payments.core.repository import (
    get_order_locked,
    get_payment_by_reference,
    get_webhook_event,
    record_transaction,
)
from app.payments.core.service import (
    finalize_verified_custom_qr_payment,
    mark_payment_review_required,
    notify_custom_qr_event,
)
from app.payments.core.status_machine import assert_valid_transition
from app.payments.custom_qr.errors import (
    CustomQRInvalidSignatureError,
    CustomQRReplayError,
    CustomQRVerificationError,
)
from app.payments.custom_qr.provider import CustomQRProvider, get_custom_qr_provider
from app.payments.custom_qr.types import CustomQRPaymentStatus, WebhookRequestEnvelope
from app.payments.custom_qr.verification import verify_payment_claims
from app.services import security_service

WEBHOOK_REPLAY_WINDOW_MINUTES = 10


def _sanitize_raw_body(raw_body: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(raw_body.decode("utf-8", errors="ignore"))
        if isinstance(parsed, dict):
            return scrub_sensitive_data(parsed)
    except Exception:
        pass
    return {"raw_preview": raw_body[:300].decode("utf-8", errors="ignore")}


def _check_replay_window(event_timestamp: Optional[datetime], now: datetime) -> bool:
    if event_timestamp is None:
        return True
    ts = event_timestamp.astimezone(timezone.utc) if event_timestamp.tzinfo else event_timestamp.replace(tzinfo=timezone.utc)
    delta = abs((now - ts).total_seconds())
    return delta <= (WEBHOOK_REPLAY_WINDOW_MINUTES * 60)


def process_custom_qr_webhook(
    db: Session,
    *,
    raw_body: bytes,
    headers: dict[str, str],
    request_ip: Optional[str] = None,
    provider: Optional[CustomQRProvider] = None,
) -> dict[str, Any]:
    """Authenticate, deduplicate, validate, and atomically process a Custom Dynamic UPI QR webhook."""
    now = datetime.now(timezone.utc)
    active_provider = provider or get_custom_qr_provider()
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    sig_present = bool(hdrs.get("x-custom-qr-signature") or hdrs.get("x-webhook-signature") or hdrs.get("x-signature"))
    body_sha = hashlib.sha256(raw_body or b"").hexdigest()
    sanitized_preview = _sanitize_raw_body(raw_body or b"")

    envelope = WebhookRequestEnvelope(
        raw_body=raw_body or b"",
        headers=hdrs,
        request_ip=request_ip,
        received_at=now,
    )

    # 1. Authenticate webhook signature strictly BEFORE parsing/confirming anything
    if not active_provider.verify_webhook(envelope):
        evt_id = f"rej_sig_{body_sha[:16]}_{int(now.timestamp())}"
        db.add(
            CustomQRWebhookEvent(
                provider_name=active_provider.provider_name,
                event_id=evt_id,
                event_type=str(sanitized_preview.get("event_type") or "invalid_signature")[:120],
                signature_header_present=sig_present,
                signature_verified=False,
                replay_check_passed=False,
                processed=False,
                processing_status="REJECTED_SIGNATURE",
                processing_error="Webhook cryptographic signature verification failed.",
                request_ip=request_ip,
                payload_sha256=body_sha,
                payload_sanitized=sanitized_preview,
                received_at=now,
            )
        )
        record_custom_qr_audit(
            db,
            action="webhook.signature_rejected",
            ip_address=request_ip,
            details={"provider": active_provider.provider_name, "signature_header_present": sig_present},
        )
        security_service.create_security_alert(
            db,
            alert_type="webhook_signature_invalid",
            severity="high",
            title="Invalid Custom Dynamic QR webhook signature rejected",
            description="Callback to /api/webhooks/custom-qr failed authentication and was rejected.",
            metadata={"provider": active_provider.provider_name, "ip": request_ip},
            dedupe_minutes=10,
        )
        db.commit()
        raise CustomQRInvalidSignatureError()

    # 2. Parse verified webhook payload via provider adapter
    parsed = active_provider.process_webhook(envelope)

    # 3. Replay window protection
    replay_ok = _check_replay_window(parsed.event_timestamp, now)
    if not replay_ok:
        db.add(
            CustomQRWebhookEvent(
                provider_name=active_provider.provider_name,
                event_id=f"rej_replay_{parsed.event_id}"[:180],
                event_type=parsed.event_type,
                merchant_reference=parsed.merchant_reference,
                provider_transaction_reference=parsed.provider_transaction_reference,
                signature_header_present=sig_present,
                signature_verified=True,
                replay_check_passed=False,
                processed=False,
                processing_status="REJECTED_REPLAY",
                processing_error="Webhook timestamp outside acceptable replay window.",
                request_ip=request_ip,
                payload_sha256=body_sha,
                payload_sanitized=parsed.raw_sanitized or sanitized_preview,
                received_at=now,
            )
        )
        db.commit()
        raise CustomQRReplayError()

    # 4. Idempotent duplicate event check
    existing_evt = get_webhook_event(db, active_provider.provider_name, parsed.event_id)
    if existing_evt is not None:
        return {
            "status": "duplicate",
            "event_id": parsed.event_id,
            "processed": existing_evt.processed,
            "message": "Webhook event already recorded and processed idempotently.",
        }

    # 5. Resolve internal payment record
    lookup_ref = parsed.merchant_reference or parsed.provider_payment_reference or parsed.provider_transaction_reference or ""
    payment = get_payment_by_reference(db, lookup_ref, for_update=True)

    evt_row = CustomQRWebhookEvent(
        provider_name=active_provider.provider_name,
        event_id=parsed.event_id[:180],
        event_type=parsed.event_type[:120],
        custom_qr_payment_id=payment.id if payment else None,
        merchant_reference=parsed.merchant_reference,
        provider_transaction_reference=parsed.provider_transaction_reference,
        signature_header_present=sig_present,
        signature_verified=True,
        replay_check_passed=True,
        processed=False,
        processing_status="RECEIVED",
        request_ip=request_ip,
        payload_sha256=body_sha,
        payload_sanitized=parsed.raw_sanitized or sanitized_preview,
        received_at=now,
    )
    db.add(evt_row)
    db.flush()

    if payment is None:
        evt_row.processed = False
        evt_row.processing_status = "FAILED"
        evt_row.processing_error = f"No matching Custom QR payment found for reference '{lookup_ref}'."
        db.commit()
        return {
            "status": "unmatched",
            "event_id": parsed.event_id,
            "message": "Webhook logged; no matching payment record found.",
        }

    order = get_order_locked(db, payment.order_id)
    if order is None:
        evt_row.processing_status = "FAILED"
        evt_row.processing_error = "Associated order record missing."
        db.commit()
        return {"status": "unmatched", "event_id": parsed.event_id}

    record_transaction(
        db,
        payment=payment,
        transaction_type="webhook_update",
        status=parsed.status.value,
        source="webhook",
        amount=parsed.amount,
        currency=parsed.currency,
        provider_transaction_reference=parsed.provider_transaction_reference,
        raw_summary_sanitized=parsed.raw_sanitized or sanitized_preview,
    )

    if parsed.status == CustomQRPaymentStatus.SUCCESS:
        try:
            verify_payment_claims(
                payment=payment,
                order=order,
                reported_merchant_reference=parsed.merchant_reference or payment.merchant_reference,
                reported_amount=parsed.amount,
                reported_currency=parsed.currency,
                reported_merchant_id=parsed.merchant_id,
                reported_status=parsed.status,
                reported_provider_tx_ref=parsed.provider_transaction_reference,
            )
        except CustomQRVerificationError as exc:
            mark_payment_review_required(
                db,
                payment=payment,
                order=order,
                reason=exc.message,
                discrepancy_type=exc.discrepancy_type or "amount_mismatch",
                provider_amount=parsed.amount,
                provider_tx_ref=parsed.provider_transaction_reference,
                provider_status=parsed.status.value,
                source="webhook",
            )
            evt_row.processed = True
            evt_row.processing_status = "PROCESSED"
            evt_row.processing_error = exc.message
            evt_row.processed_at = now
            db.commit()
            return {
                "status": "review_required",
                "event_id": parsed.event_id,
                "reason": exc.message,
            }

        _order, _pay, token_code = finalize_verified_custom_qr_payment(
            db,
            order=order,
            payment=payment,
            provider_transaction_reference=parsed.provider_transaction_reference or "",
            verified_at=parsed.event_timestamp or now,
            source="webhook",
            raw_summary=parsed.raw_sanitized or {},
        )
        evt_row.processed = True
        evt_row.processing_status = "PROCESSED"
        evt_row.processed_at = now
        db.commit()
        for pr_id in db.info.pop("_pending_guest_refund_ids", []):
            from app.services.refund_service import dispatch_guest_pending_refund

            dispatch_guest_pending_refund(db, pr_id)
        return {
            "status": "processed",
            "event_id": parsed.event_id,
            "payment_status": _pay.status,
            "pickup_token": token_code,
        }

    if parsed.status == CustomQRPaymentStatus.FAILED and payment.status != "SUCCESS":
        prev = payment.status
        payment.status = assert_valid_transition(prev, "FAILED")
        payment.failure_code = parsed.failure_code
        payment.failure_reason = (parsed.failure_reason or "Payment failed at UPI provider")[:255]
        order.payment_status = "FAILED"
        record_custom_qr_audit(
            db,
            action="payment.failed",
            custom_qr_payment_id=payment.id,
            order_id=order.id,
            previous_status=prev,
            new_status="FAILED",
            details={"reason": payment.failure_reason, "event_id": parsed.event_id},
        )
        notify_custom_qr_event(
            db,
            order,
            event_type="custom_qr_payment_failed",
            title=f"Payment Failed • {order.order_number}",
            message=f"Your UPI payment failed ({payment.failure_reason}). You can retry on your order page.",
            priority="high",
        )
    elif parsed.status == CustomQRPaymentStatus.EXPIRED and payment.status not in ("SUCCESS", "REFUNDED"):
        prev = payment.status
        payment.status = assert_valid_transition(prev, "EXPIRED")
        record_custom_qr_audit(
            db,
            action="payment.expired",
            custom_qr_payment_id=payment.id,
            order_id=order.id,
            previous_status=prev,
            new_status="EXPIRED",
            details={"event_id": parsed.event_id},
        )
        notify_custom_qr_event(
            db,
            order,
            event_type="custom_qr_payment_expired",
            title=f"QR Expired • {order.order_number}",
            message="Your dynamic UPI QR code expired. Generate a fresh QR to complete payment.",
            priority="normal",
        )
    elif parsed.status == CustomQRPaymentStatus.PROCESSING and payment.status in ("CREATED", "PENDING"):
        payment.status = assert_valid_transition(payment.status, "PROCESSING")

    evt_row.processed = True
    evt_row.processing_status = "PROCESSED"
    evt_row.processed_at = now
    db.commit()
    return {
        "status": "processed",
        "event_id": parsed.event_id,
        "payment_status": payment.status,
    }

