"""Admin Payment & Stock Protection Monitoring API Routes."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.permissions import (
    ROLE_CANTEEN_MANAGER,
    ROLE_COLLEGE_ADMIN,
    ROLE_INVENTORY_MANAGER,
    ROLE_SUPER_ADMIN,
    AuthenticatedPrincipal,
    enforce_canteen_scope,
    require_roles,
)
from app.models.menu import FoodItem
from app.models.order import Order
from app.models.stock_reservation import RefundTransaction
from app.services import stock_reservation_service as srs

router = APIRouter(prefix="/stock-protection", tags=["Stock Reservation & Refund Protection"])


class ItemStockAdjustIn(BaseModel):
    stock_quantity: Optional[int] = Field(default=None, ge=0)
    notes: str = Field(default="Manual stock update", max_length=255)


@router.get("/dashboard")
def get_monitoring_dashboard(
    canteen_id: Optional[UUID] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    if canteen_id is not None:
        enforce_canteen_scope(principal, canteen_id)
    elif principal.assigned_canteen_id and not any(
        r in principal.roles for r in (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)
    ):
        canteen_id = principal.assigned_canteen_id
    return srs.get_payment_stock_monitoring_dashboard(db, canteen_id=canteen_id)


@router.get("/reservations")
def list_reservations(
    canteen_id: Optional[UUID] = Query(default=None),
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=250),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    if canteen_id is not None:
        enforce_canteen_scope(principal, canteen_id)
    elif principal.assigned_canteen_id and not any(
        r in principal.roles for r in (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)
    ):
        canteen_id = principal.assigned_canteen_id
    return srs.list_stock_reservations(db, canteen_id=canteen_id, status=status, limit=limit)


@router.get("/refunds")
def list_refunds(
    canteen_id: Optional[UUID] = Query(default=None),
    status: Optional[str] = Query(default=None),
    method: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=250),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    if canteen_id is not None:
        enforce_canteen_scope(principal, canteen_id)
    elif principal.assigned_canteen_id and not any(
        r in principal.roles for r in (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)
    ):
        canteen_id = principal.assigned_canteen_id
    return srs.list_refund_transactions(db, canteen_id=canteen_id, status=status, refund_method=method, limit=limit)


@router.get("/orders/{order_id}/timeline")
def get_order_timeline(
    order_id: UUID,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    order = db.get(Order, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Order not found")
    enforce_canteen_scope(principal, order.canteen_id)
    return srs.get_order_payment_timeline(db, order_id)


@router.post("/refunds/{refund_id}/retry")
def retry_refund(
    refund_id: UUID,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    refund = db.get(RefundTransaction, refund_id)
    if refund is None:
        raise HTTPException(status_code=404, detail="Refund transaction not found")
    enforce_canteen_scope(principal, refund.canteen_id)
    stats = srs.retry_failed_refunds(db, force_refund_id=refund_id, actor_user_id=principal.user.id)
    db.refresh(refund)
    return {
        "stats": stats,
        "refund": {
            "id": str(refund.id),
            "refund_reference": refund.refund_reference,
            "status": refund.status,
            "provider_refund_id": refund.provider_refund_id,
            "retry_count": refund.retry_count,
            "failure_reason": refund.failure_reason,
        },
    }


@router.post("/sweep-expired")
def sweep_expired_and_retry(
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    res_stats = srs.release_expired_stock_reservations(db, check_gateway=True)
    ref_stats = srs.retry_failed_refunds(db, actor_user_id=principal.user.id)
    return {"reservations": res_stats, "refunds": ref_stats}


@router.patch("/items/{item_id}/stock")
def update_item_stock(
    item_id: UUID,
    payload: ItemStockAdjustIn,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_INVENTORY_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    item = db.get(FoodItem, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Food item not found")
    enforce_canteen_scope(principal, item.canteen_id)
    updated = srs.adjust_item_stock(
        db,
        food_item_id=item_id,
        stock_quantity=payload.stock_quantity,
        actor_user_id=principal.user.id,
        notes=payload.notes,
    )
    return {
        "id": str(updated.id),
        "name": updated.name,
        "stock_quantity": updated.stock_quantity,
        "reserved_quantity": int(updated.reserved_quantity or 0),
        "available_stock": updated.available_stock,
    }
