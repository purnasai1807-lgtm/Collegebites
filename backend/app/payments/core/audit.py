"""Secret-scrubbed audit logging for Custom Dynamic UPI QR operations."""

from __future__ import annotations

from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.logging import scrub_sensitive_data
from app.models.custom_qr import CustomQRPaymentAuditLog
from app.services.audit_service import record_audit_log


def record_custom_qr_audit(
    db: Session,
    *,
    action: str,
    custom_qr_payment_id: Optional[UUID] = None,
    order_id: Optional[UUID] = None,
    actor_user_id: Optional[UUID] = None,
    actor_role: Optional[str] = None,
    previous_status: Optional[str] = None,
    new_status: Optional[str] = None,
    ip_address: Optional[str] = None,
    details: Optional[dict[str, Any]] = None,
    mirror_global_audit: bool = True,
) -> CustomQRPaymentAuditLog:
    sanitized = scrub_sensitive_data(details or {})
    entry = CustomQRPaymentAuditLog(
        custom_qr_payment_id=custom_qr_payment_id,
        order_id=order_id,
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action=action[:120],
        previous_status=previous_status,
        new_status=new_status,
        ip_address=ip_address,
        details_sanitized=sanitized,
    )
    db.add(entry)
    if mirror_global_audit:
        record_audit_log(
            db,
            action=f"custom_qr.{action}",
            entity_type="custom_qr_payment",
            entity_id=str(custom_qr_payment_id or order_id or "config"),
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            ip_address=ip_address,
            details={
                "previous_status": previous_status,
                "new_status": new_status,
                **sanitized,
            },
        )
    return entry

