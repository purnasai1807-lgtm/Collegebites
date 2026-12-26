"""Reconciliation engine for Custom Dynamic UPI QR payments.

Detects:
- amount discrepancies
- currency discrepancies
- duplicate transaction references
- missing webhooks (provider shows SUCCESS while internal record is still PENDING/EXPIRED)
- late payments (success after cancel/expiry)
- settlement mismatches
- provider outages (never discards discrepancies!)
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.custom_qr import (
    CustomQRPayment,
    CustomQRReconciliation,
    CustomQRSettlement,
    CustomQRWebhookEvent,
)
from app.payments.core.audit import record_custom_qr_audit
from app.payments.core.repository import get_order_locked
from app.payments.core.service import finalize_verified_custom_qr_payment, mark_payment_review_required
from app.payments.custom_qr.errors import CustomQRError, CustomQRVerificationError
from app.payments.custom_qr.provider import CustomQRProvider, get_custom_qr_provider
from app.payments.custom_qr.types import CustomQRPaymentStatus, SettlementQueryRequest
from app.payments.custom_qr.verification import verify_payment_claims


def reconcile_single_payment(
    db: Session,
    *,
    payment: CustomQRPayment,
    actor_user_id: Optional[UUID] = None,
    provider: Optional[CustomQRProvider] = None,
) -> CustomQRReconciliation:
    """Reconcile one Custom Dynamic UPI QR payment against the provider's authoritative API."""
    now = datetime.now(timezone.utc)
    active_provider = provider or get_custom_qr_provider()
    order = get_order_locked(db, payment.order_id)

    rec = db.scalar(
        select(CustomQRReconciliation).where(CustomQRReconciliation.custom_qr_payment_id == payment.id)
    )
    if rec is None:
        rec = CustomQRReconciliation(
            custom_qr_payment_id=payment.id,
            order_id=payment.order_id,
            expected_amount=payment.amount,
            currency=payment.currency,
            status="PENDING",
            discrepancy_type="none",
        )
        db.add(rec)
        db.flush()

    try:
        prov_status = active_provider.reconcile_payment(
            payment.provider_payment_reference or payment.merchant_reference
        )
    except CustomQRError as exc:
        rec.status = "PENDING"
        rec.discrepancy_type = "provider_unavailable"
        rec.notes = f"Provider lookup skipped/unavailable: {exc.message}"
        rec.reconciled_at = now
        rec.reconciled_by_user_id = actor_user_id
        db.flush()
        return rec

    rec.provider_status = prov_status.status.value
    rec.provider_amount = prov_status.amount
    rec.provider_transaction_reference = prov_status.provider_transaction_reference or rec.provider_transaction_reference
    rec.discrepancy_amount = (payment.amount - prov_status.amount).quantize(Decimal("0.01"))
    rec.reconciled_at = now
    rec.reconciled_by_user_id = actor_user_id

    if prov_status.status == CustomQRPaymentStatus.SUCCESS and order is not None:
        has_webhook = db.scalar(
            select(CustomQRWebhookEvent.id).where(
                CustomQRWebhookEvent.custom_qr_payment_id == payment.id,
                CustomQRWebhookEvent.signature_verified.is_(True),
            )
        )
        try:
            verify_payment_claims(
                payment=payment,
                order=order,
                reported_merchant_reference=prov_status.merchant_reference,
                reported_amount=prov_status.amount,
                reported_currency=prov_status.currency,
                reported_merchant_id=prov_status.merchant_id,
                reported_status=prov_status.status,
                reported_provider_tx_ref=prov_status.provider_transaction_reference,
            )
        except CustomQRVerificationError as exc:
            mark_payment_review_required(
                db,
                payment=payment,
                order=order,
                reason=exc.message,
                discrepancy_type=exc.discrepancy_type or "amount_mismatch",
                provider_amount=prov_status.amount,
                provider_tx_ref=prov_status.provider_transaction_reference,
                provider_status=prov_status.status.value,
                source="reconcile",
                actor_user_id=actor_user_id,
            )
            rec.status = "DISCREPANCY"
            rec.discrepancy_type = exc.discrepancy_type or "amount_mismatch"
            rec.notes = exc.message
            return rec

        if payment.status != "SUCCESS":
            disc_type = "late_payment" if order.status in ("CANCELLED", "REJECTED") else ("missing_webhook" if not has_webhook else "none")
            finalize_verified_custom_qr_payment(
                db,
                order=order,
                payment=payment,
                provider_transaction_reference=prov_status.provider_transaction_reference or "",
                verified_at=prov_status.paid_at or now,
                source="reconcile",
                actor_user_id=actor_user_id,
                raw_summary=prov_status.raw_sanitized,
            )
            if payment.status == "REVIEW_REQUIRED":
                rec.status = "REVIEW_REQUIRED"
                rec.discrepancy_type = disc_type if disc_type != "none" else "late_payment"
                rec.notes = payment.review_reason
            else:
                rec.status = "MATCHED"
                rec.discrepancy_type = disc_type
                rec.notes = "Recovered via authoritative reconciliation." if disc_type == "missing_webhook" else "Matched with provider."
        else:
            rec.status = "MATCHED"
            rec.discrepancy_type = "none" if has_webhook else "missing_webhook"
            rec.notes = "Verified match."
    elif prov_status.status in (CustomQRPaymentStatus.FAILED, CustomQRPaymentStatus.EXPIRED, CustomQRPaymentStatus.CANCELLED):
        rec.status = "FAILED" if payment.status != "SUCCESS" else "DISCREPANCY"
        rec.discrepancy_type = "none" if payment.status != "SUCCESS" else "settlement_mismatch"
        rec.notes = f"Provider reports terminal status {prov_status.status.value}."
    else:
        rec.status = "PENDING"
        rec.discrepancy_type = "none"
        rec.notes = f"Provider reports status {prov_status.status.value}."

    record_custom_qr_audit(
        db,
        action="reconciliation.checked",
        custom_qr_payment_id=payment.id,
        order_id=payment.order_id,
        actor_user_id=actor_user_id,
        details={"status": rec.status, "discrepancy_type": rec.discrepancy_type},
    )
    return rec


def run_batch_reconciliation(
    db: Session,
    *,
    canteen_id: Optional[UUID] = None,
    actor_user_id: Optional[UUID] = None,
    limit: int = 100,
    provider: Optional[CustomQRProvider] = None,
) -> dict[str, Any]:
    stmt = select(CustomQRPayment).where(
        CustomQRPayment.status.in_(("CREATED", "PENDING", "PROCESSING", "EXPIRED", "REVIEW_REQUIRED", "SUCCESS"))
    )
    if canteen_id:
        stmt = stmt.where(CustomQRPayment.canteen_id == canteen_id)
    rows = list(db.scalars(stmt.order_by(CustomQRPayment.created_at.desc()).limit(max(1, min(500, limit)))).all())

    counts = {"checked": 0, "matched": 0, "discrepancy": 0, "review_required": 0, "pending": 0, "failed": 0}
    for pay in rows:
        rec = reconcile_single_payment(db, payment=pay, actor_user_id=actor_user_id, provider=provider)
        counts["checked"] += 1
        st = rec.status.lower()
        if st in counts:
            counts[st] += 1
    db.commit()
    return counts


def sync_settlements(
    db: Session,
    *,
    start_date: date,
    end_date: date,
    provider: Optional[CustomQRProvider] = None,
) -> list[CustomQRSettlement]:
    active_provider = provider or get_custom_qr_provider()
    records = active_provider.fetch_settlement_details(SettlementQueryRequest(start_date=start_date, end_date=end_date))
    saved: list[CustomQRSettlement] = []
    for item in records:
        existing = db.scalar(
            select(CustomQRSettlement).where(
                CustomQRSettlement.provider_name == active_provider.provider_name,
                CustomQRSettlement.settlement_reference == item.settlement_reference,
            )
        )
        if existing:
            existing.gross_amount = item.gross_amount
            existing.fee_amount = item.fee_amount
            existing.tax_amount = item.tax_amount
            existing.net_amount = item.net_amount
            existing.transaction_count = item.transaction_count
            existing.status = item.status
            existing.utr_reference = item.utr_reference
            existing.details_sanitized = item.details_sanitized
            saved.append(existing)
        else:
            row = CustomQRSettlement(
                provider_name=active_provider.provider_name,
                settlement_reference=item.settlement_reference,
                settlement_date=item.settlement_date,
                gross_amount=item.gross_amount,
                fee_amount=item.fee_amount,
                tax_amount=item.tax_amount,
                net_amount=item.net_amount,
                currency=item.currency,
                transaction_count=item.transaction_count,
                status=item.status,
                utr_reference=item.utr_reference,
                details_sanitized=item.details_sanitized,
            )
            db.add(row)
            saved.append(row)
    db.commit()
    return saved

