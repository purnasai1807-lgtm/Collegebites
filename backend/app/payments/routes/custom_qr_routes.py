"""FastAPI routers for the independent Custom Dynamic UPI QR payment system.

Mounts:
- `custom_qr_router` under `/api/v1/payments/custom-qr/*`
- `custom_qr_webhook_router` directly at `/api/webhooks/custom-qr`
Completely separate from Razorpay routes and webhook endpoints.
"""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import (
    ROLE_CANTEEN_MANAGER,
    ROLE_CASHIER,
    ROLE_COLLEGE_ADMIN,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
    ROLE_SUPER_ADMIN,
    AuthenticatedPrincipal,
    client_ip_from_request,
    get_optional_principal,
    require_roles,
    scoped_canteen_for_principal,
)
from app.payments.controllers import custom_qr_controller as ctrl
from app.payments.validators.custom_qr_validators import (
    CustomQRCheckoutRequest,
    CustomQRReconcileBatchRequest,
    CustomQRRefundRequest,
    CustomQRSettlementSyncRequest,
)

custom_qr_router = APIRouter(prefix="/payments/custom-qr", tags=["Payments (Custom Dynamic UPI QR)"])
custom_qr_webhook_router = APIRouter(tags=["Webhooks (Custom Dynamic UPI QR)"])

STAFF_READ_ROLES = (
    ROLE_SUPER_ADMIN,
    ROLE_COLLEGE_ADMIN,
    ROLE_CANTEEN_MANAGER,
    ROLE_CASHIER,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
)
ADMIN_ROLES = (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)
ADMIN_OR_MANAGER_ROLES = (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)


@custom_qr_router.get("/config")
def get_custom_qr_public_config():
    """Return non-secret activation status for student checkout UI."""
    return ctrl.handle_get_config()


@custom_qr_router.post("/checkout", status_code=201)
def custom_qr_checkout(
    payload: CustomQRCheckoutRequest,
    request: Request,
    x_guest_session_id: Optional[str] = Header(default=None),
    x_idempotency_key: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    if not payload.idempotency_key and x_idempotency_key and x_idempotency_key.strip():
        payload.idempotency_key = x_idempotency_key.strip()[:120]
    return ctrl.handle_checkout(
        db,
        payload,
        user_id=principal.user.id if principal else None,
        guest_session_id=x_guest_session_id,
        ip_address=client_ip_from_request(request),
    )


@custom_qr_router.get("/orders/{order_number}")
def get_custom_qr_by_order(
    order_number: str,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    is_staff = bool(principal and principal.has_role(*STAFF_READ_ROLES))
    staff_cid = None if (not is_staff or principal.has_role(*ADMIN_ROLES)) else principal.assigned_canteen_id
    return ctrl.handle_get_by_order_number(
        db,
        order_number,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        staff_canteen_id=staff_cid,
        guest_access_token=guest_token or x_guest_token,
    )


@custom_qr_router.post("/orders/{order_id}/verify")
def verify_custom_qr_status(
    order_id: UUID,
    request: Request,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    is_staff = bool(principal and principal.has_role(*STAFF_READ_ROLES))
    staff_cid = None if (not is_staff or principal.has_role(*ADMIN_ROLES)) else principal.assigned_canteen_id
    return ctrl.handle_verify_status(
        db,
        order_id,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        staff_canteen_id=staff_cid,
        guest_access_token=guest_token or x_guest_token,
        ip_address=client_ip_from_request(request),
    )


@custom_qr_router.post("/orders/{order_id}/regenerate")
def regenerate_custom_qr(
    order_id: UUID,
    request: Request,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    is_staff = bool(principal and principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_CASHIER))
    staff_cid = None if (not is_staff or principal.has_role(*ADMIN_ROLES)) else principal.assigned_canteen_id
    return ctrl.handle_regenerate_qr(
        db,
        order_id,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        staff_canteen_id=staff_cid,
        guest_access_token=guest_token or x_guest_token,
        ip_address=client_ip_from_request(request),
    )


@custom_qr_router.post("/orders/{order_id}/cancel")
def cancel_custom_qr(
    order_id: UUID,
    request: Request,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    is_staff = bool(principal and principal.has_role(*ADMIN_OR_MANAGER_ROLES))
    return ctrl.handle_cancel_payment(
        db,
        order_id,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        guest_access_token=guest_token or x_guest_token,
        ip_address=client_ip_from_request(request),
    )


@custom_qr_router.get("/staff/payments")
def staff_list_custom_qr_payments(
    canteen_id: Optional[UUID] = Query(default=None),
    status: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(require_roles(*STAFF_READ_ROLES)),
    db: Session = Depends(get_db),
):
    """Read-only Custom QR lookup for canteen staff (staff cannot mark unverified payments paid)."""
    scoped_cid = scoped_canteen_for_principal(principal, canteen_id)
    return ctrl.handle_staff_lookup(db, canteen_id=scoped_cid, status=status, search=search, limit=limit, offset=offset)


# ---- Admin Configuration, Analytics, Reconciliation, Refunds, Settlements, Audits ----

@custom_qr_router.get("/admin/summary")
def admin_custom_qr_summary(
    canteen_id: Optional[UUID] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_OR_MANAGER_ROLES)),
    db: Session = Depends(get_db),
):
    scoped_cid = scoped_canteen_for_principal(principal, canteen_id)
    return ctrl.handle_admin_summary(db, canteen_id=scoped_cid)


@custom_qr_router.get("/admin/config")
def admin_custom_qr_config(
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
):
    return ctrl.handle_get_config()


@custom_qr_router.post("/admin/config/probe")
def admin_custom_qr_probe(
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
):
    return ctrl.handle_admin_connection_probe()


@custom_qr_router.get("/admin/webhooks")
def admin_custom_qr_webhooks(
    processing_status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_webhooks(db, processing_status=processing_status, limit=limit)


@custom_qr_router.post("/admin/reconcile")
def admin_custom_qr_reconcile_batch(
    payload: CustomQRReconcileBatchRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_reconcile_batch(db, payload, actor_user_id=principal.user.id)


@custom_qr_router.post("/admin/reconcile/{payment_id}")
def admin_custom_qr_reconcile_one(
    payment_id: UUID,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_reconcile_one(db, payment_id, actor_user_id=principal.user.id)


@custom_qr_router.get("/admin/reconciliations")
def admin_custom_qr_reconciliations(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_OR_MANAGER_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_list_reconciliations(db, status=status, limit=limit)


@custom_qr_router.post("/admin/payments/{payment_id}/refund")
def admin_custom_qr_refund(
    payment_id: UUID,
    payload: CustomQRRefundRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    role = next(iter(principal.roles), None)
    return ctrl.handle_admin_initiate_refund(db, payment_id, payload, actor_user_id=principal.user.id, actor_role=role)


@custom_qr_router.get("/admin/refunds")
def admin_custom_qr_list_refunds(
    payment_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_OR_MANAGER_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_list_refunds(db, payment_id=payment_id, limit=limit)


@custom_qr_router.get("/admin/settlements")
def admin_custom_qr_list_settlements(
    limit: int = Query(default=100, ge=1, le=300),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_OR_MANAGER_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_list_settlements(db, limit=limit)


@custom_qr_router.post("/admin/settlements/sync")
def admin_custom_qr_sync_settlements(
    payload: CustomQRSettlementSyncRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_sync_settlements(db, payload)


@custom_qr_router.get("/admin/audit-logs")
def admin_custom_qr_audit_logs(
    payment_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=300),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    return ctrl.handle_admin_list_audit_logs(db, payment_id=payment_id, limit=limit)


# ---- Dedicated Provider Webhook Endpoint: /api/webhooks/custom-qr ----

@custom_qr_webhook_router.post("/api/webhooks/custom-qr")
async def custom_qr_webhook_endpoint(
    request: Request,
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    headers = {k: v for k, v in request.headers.items()}
    return ctrl.handle_webhook(
        db,
        raw_body=raw_body,
        headers=headers,
        request_ip=client_ip_from_request(request),
    )

