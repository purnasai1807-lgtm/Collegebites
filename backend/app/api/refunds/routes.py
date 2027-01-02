"""Unified Refunds (Wallet + Razorpay + Partial), Admin Refund Exports & Reservation Status Routes."""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.permissions import (
    ROLE_CANTEEN_MANAGER,
    ROLE_COLLEGE_ADMIN,
    ROLE_SUPER_ADMIN,
    AuthenticatedPrincipal,
    enforce_canteen_scope,
    get_current_principal,
    require_roles,
)
from app.models.order import Order
from app.models.stock_reservation import RefundTransaction, StockReservation
from app.services import stock_reservation_service as srs

router = APIRouter(tags=["Unified Refunds & Reservations"])

ADMIN_ROLES = (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)


class CreateRefundIn(BaseModel):
    order_id: UUID
    amount: Optional[Decimal] = Field(default=None, gt=Decimal("0.00"))
    method: str = Field(default="razorpay", pattern="^(wallet|razorpay)$")
    reason: str = Field(default="Eligible refund request", min_length=3, max_length=255)
    idempotency_key: Optional[str] = Field(default=None, max_length=160)


class SelectRefundMethodIn(BaseModel):
    method: str = Field(pattern="^(wallet|razorpay)$")


class UserRefundRequestIn(BaseModel):
    order_id: UUID
    method: str = Field(default="wallet", pattern="^(wallet|razorpay)$")
    reason: str = Field(min_length=3, max_length=255)


class RejectRefundIn(BaseModel):
    reason: str = Field(min_length=3, max_length=240)


class SelfCancelAutoRefundIn(BaseModel):
    order_id: UUID
    method: str = Field(default="wallet", pattern="^(wallet|razorpay)$")
    confirm_checked: bool
    confirmation_text: str = Field(min_length=1, max_length=24)
    password: str = Field(min_length=1, max_length=200)
    reason: str = Field(default="Customer double-verified auto-refund before preparation", min_length=3, max_length=255)


def _serialize_refund(r: RefundTransaction, order_number: Optional[str] = None) -> dict:
    return {
        "id": str(r.id),
        "refund_reference": r.refund_reference,
        "idempotency_key": r.idempotency_key,
        "order_id": str(r.order_id),
        "order_number": order_number,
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
        "failure_reason": r.failure_reason,
        "initiated_at": r.initiated_at.isoformat() if r.initiated_at else None,
        "completed_at": r.completed_at.isoformat() if r.completed_at else None,
    }


@router.get("/reservations/{reservation_id}")
def get_reservation(
    reservation_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    res = db.scalar(
        select(StockReservation)
        .options(selectinload(StockReservation.items))
        .where(StockReservation.id == reservation_id)
    )
    if res is None:
        raise HTTPException(status_code=404, detail="Stock reservation not found")
    is_admin = principal.has_role(*ADMIN_ROLES)
    if is_admin:
        enforce_canteen_scope(principal, res.canteen_id)
    elif res.user_id != principal.user.id:
        raise HTTPException(status_code=403, detail="Not authorized to view this reservation")
    return {
        "id": str(res.id),
        "reservation_code": res.reservation_code,
        "order_id": str(res.order_id),
        "status": res.status,
        "expires_at": res.expires_at.isoformat() if res.expires_at else None,
        "confirmed_at": res.confirmed_at.isoformat() if res.confirmed_at else None,
        "released_at": res.released_at.isoformat() if res.released_at else None,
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


@router.post("/refunds/request", status_code=201)
def user_request_refund(
    payload: UserRefundRequestIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    """Logged-in user submits a refund request for admin review (never self-approves payout)."""
    refund = srs.submit_user_refund_request(
        db,
        order_id=payload.order_id,
        user_id=principal.user.id,
        method=payload.method,
        reason=payload.reason,
    )
    order = db.get(Order, refund.order_id)
    out = _serialize_refund(refund, order.order_number if order else None)
    out["requires_admin_approval"] = True
    return out


@router.post("/refunds/self-cancel-refund", status_code=201)
def self_cancel_auto_refund_endpoint(
    payload: SelfCancelAutoRefundIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    """Double-verified automatic refund for a logged-in user's pre-preparation paid order."""
    from app.core.security import verify_password

    if not payload.confirm_checked:
        raise HTTPException(status_code=400, detail="Please tick the confirmation checkbox to proceed.")
    if payload.confirmation_text.strip().upper() != "REFUND":
        raise HTTPException(status_code=400, detail="Type REFUND exactly to confirm this automatic refund.")
    if not verify_password(payload.password, principal.user.password_hash):
        raise HTTPException(status_code=403, detail="Account password verification failed. Refund cancelled.")
    refund = srs.self_cancel_and_auto_refund_order(
        db,
        order_id=payload.order_id,
        user_id=principal.user.id,
        method=payload.method,
        reason=payload.reason,
    )
    order = db.get(Order, refund.order_id)
    return _serialize_refund(refund, order.order_number if order else None)


@router.get("/refunds/my")
def list_my_refunds(
    limit: int = Query(default=100, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    return srs.list_user_refund_transactions(db, user_id=principal.user.id, limit=limit)


@router.post("/refunds", status_code=201)
def create_refund(
    payload: CreateRefundIn,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    order = db.get(Order, payload.order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    enforce_canteen_scope(principal, order.canteen_id)
    refund = srs.create_refund_request(
        db,
        order_id=payload.order_id,
        amount=payload.amount,
        method=payload.method,
        reason=payload.reason,
        idempotency_key=payload.idempotency_key,
        actor_user_id=principal.user.id,
        source="admin_refund_api",
    )
    return _serialize_refund(refund, order.order_number)


@router.get("/refunds/{refund_id}")
def get_refund(
    refund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    refund = db.get(RefundTransaction, refund_id)
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    order = db.get(Order, refund.order_id)
    is_admin = principal.has_role(*ADMIN_ROLES)
    if is_admin:
        if order is not None:
            enforce_canteen_scope(principal, order.canteen_id)
    elif not order or order.customer_id != principal.user.id:
        raise HTTPException(status_code=403, detail="Not authorized to view this refund")
    return _serialize_refund(refund, order.order_number if order else None)


@router.post("/refunds/{refund_id}/select-method")
def select_refund_method_endpoint(
    refund_id: UUID,
    payload: SelectRefundMethodIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    refund = db.get(RefundTransaction, refund_id)
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    is_admin = principal.has_role(*ADMIN_ROLES)
    if is_admin:
        enforce_canteen_scope(principal, refund.canteen_id)
    updated = srs.select_refund_method(
        db,
        refund_id=refund_id,
        method=payload.method,
        actor_user_id=principal.user.id,
        is_admin=is_admin,
    )
    order = db.get(Order, updated.order_id)
    return _serialize_refund(updated, order.order_number if order else None)


@router.get("/admin/refunds")
def admin_list_refunds(
    canteen_id: Optional[UUID] = Query(default=None),
    status: Optional[str] = Query(default=None),
    method: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=250),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    if canteen_id is not None:
        enforce_canteen_scope(principal, canteen_id)
    elif principal.assigned_canteen_id and not any(
        r in principal.roles for r in (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)
    ):
        canteen_id = principal.assigned_canteen_id
    return srs.list_refund_transactions(
        db,
        canteen_id=canteen_id,
        status=status,
        refund_method=method,
        limit=limit,
    )


@router.post("/admin/refunds/{refund_id}/approve")
def admin_approve_refund(
    refund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    refund = db.get(RefundTransaction, refund_id)
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    enforce_canteen_scope(principal, refund.canteen_id)
    updated = srs.approve_pending_refund(db, refund_id=refund_id, actor_user_id=principal.user.id)
    order = db.get(Order, updated.order_id)
    return _serialize_refund(updated, order.order_number if order else None)


@router.post("/admin/refunds/{refund_id}/reject")
def admin_reject_refund(
    refund_id: UUID,
    payload: RejectRefundIn,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    refund = db.get(RefundTransaction, refund_id)
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    enforce_canteen_scope(principal, refund.canteen_id)
    updated = srs.reject_pending_refund(
        db,
        refund_id=refund_id,
        reason=payload.reason,
        actor_user_id=principal.user.id,
    )
    order = db.get(Order, updated.order_id)
    return _serialize_refund(updated, order.order_number if order else None)


@router.post("/admin/refunds/{refund_id}/retry")
def admin_retry_refund(
    refund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    refund = db.get(RefundTransaction, refund_id)
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    enforce_canteen_scope(principal, refund.canteen_id)
    stats = srs.retry_failed_refunds(db, force_refund_id=refund_id, actor_user_id=principal.user.id)
    db.refresh(refund)
    order = db.get(Order, refund.order_id)
    return {"stats": stats, "refund": _serialize_refund(refund, order.order_number if order else None)}


@router.get("/admin/refunds/export/csv")
def admin_export_refunds_csv(
    canteen_id: Optional[UUID] = Query(default=None),
    status: Optional[str] = Query(default=None),
    method: Optional[str] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles(*ADMIN_ROLES)),
    db: Session = Depends(get_db),
):
    if canteen_id is not None:
        enforce_canteen_scope(principal, canteen_id)
    elif principal.assigned_canteen_id and not any(
        r in principal.roles for r in (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)
    ):
        canteen_id = principal.assigned_canteen_id
    rows = srs.list_refund_transactions(
        db,
        canteen_id=canteen_id,
        status=status,
        refund_method=method,
        limit=250,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "Refund Reference",
            "Order Number",
            "Amount (INR)",
            "Method",
            "Partial",
            "Status",
            "Provider/Wallet Ref",
            "Reason",
            "Failure Reason",
            "Initiated At",
            "Completed At",
        ]
    )
    for r in rows:
        writer.writerow(
            [
                r["refund_reference"],
                r["order_number"] or r["order_id"],
                r["amount"],
                r["refund_method"],
                "YES" if r["is_partial"] else "NO",
                r["status"],
                r["provider_refund_id"] or r["wallet_transaction_id"] or "",
                r["reason"],
                r["failure_reason"] or "",
                r["initiated_at"] or "",
                r["completed_at"] or "",
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="collegebites-refunds.csv"'},
    )
