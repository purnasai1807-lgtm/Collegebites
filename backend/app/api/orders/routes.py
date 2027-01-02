from datetime import date, datetime, time, timezone
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.http_cache import set_private_no_store, set_public_cache
from app.core.rate_limit import limiter
from app.core.time_utils import get_college_tz
from app.core.permissions import (
    ROLE_CANTEEN_MANAGER,
    ROLE_CASHIER,
    ROLE_COLLEGE_ADMIN,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
    ROLE_SUPER_ADMIN,
    AuthenticatedPrincipal,
    client_ip_from_request,
    get_current_principal,
    get_optional_principal,
    scoped_counter_for_principal,
)
from app.models.order import Order, OrderItem
from app.models.payment import PickupToken
from app.schemas.order import CheckoutRequest, OrderCancelRequest, OrderOut, PickupSlotOut
from app.services import order_service

router = APIRouter(prefix="/orders", tags=["Orders & Checkout"])

STAFF_ROLES = (
    ROLE_SUPER_ADMIN,
    ROLE_COLLEGE_ADMIN,
    ROLE_CANTEEN_MANAGER,
    ROLE_CASHIER,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
)


@router.get("/slots/{canteen_id}", response_model=list[PickupSlotOut])
def get_pickup_slots(canteen_id: UUID, response: Response, db: Session = Depends(get_db)):
    set_public_cache(response, s_maxage=10, swr=20)
    return order_service.list_pickup_slots(db, canteen_id)


@router.post("/checkout", response_model=OrderOut, status_code=status.HTTP_201_CREATED)
def checkout(
    payload: CheckoutRequest,
    request: Request,
    x_guest_session_id: Optional[str] = Header(default=None),
    x_idempotency_key: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    if not payload.idempotency_key and x_idempotency_key and x_idempotency_key.strip():
        payload.idempotency_key = x_idempotency_key.strip()[:120]
    return order_service.checkout_order(
        db,
        payload,
        user_id=principal.user.id if principal else None,
        guest_session_id=x_guest_session_id,
        ip_address=client_ip_from_request(request),
    )


def _load_my_orders(
    db: Session,
    principal: AuthenticatedPrincipal,
    limit: int,
    offset: int,
    *,
    order_status: Optional[str] = None,
    q: Optional[str] = None,
    canteen_id: Optional[UUID] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
) -> list[OrderOut]:
    stmt = (
        select(Order)
        .options(selectinload(Order.items).selectinload(OrderItem.customizations), selectinload(Order.status_history))
        .where(Order.customer_id == principal.user.id, Order.is_guest.is_(False))
    )
    if order_status and order_status.strip():
        statuses = [s.strip().upper() for s in order_status.split(",") if s.strip()]
        if len(statuses) == 1:
            stmt = stmt.where(Order.status == statuses[0])
        elif statuses:
            stmt = stmt.where(Order.status.in_(statuses))
    if canteen_id:
        stmt = stmt.where(Order.canteen_id == canteen_id)
    tz = get_college_tz()
    if date_from:
        start_utc = datetime.combine(date_from, time.min, tzinfo=tz).astimezone(timezone.utc)
        stmt = stmt.where(Order.created_at >= start_utc)
    if date_to:
        end_utc = datetime.combine(date_to, time.max, tzinfo=tz).astimezone(timezone.utc)
        stmt = stmt.where(Order.created_at <= end_utc)
    if q and q.strip():
        like = f"%{q.strip()}%"
        item_match_ids = select(OrderItem.order_id).where(OrderItem.item_name.ilike(like))
        tok_match_ids = select(PickupToken.order_id).where(PickupToken.token_code.ilike(like))
        stmt = stmt.where(
            or_(
                Order.order_number.ilike(like),
                Order.id.in_(item_match_ids),
                Order.id.in_(tok_match_ids),
            )
        )
    orders = db.scalars(stmt.order_by(Order.created_at.desc()).offset(offset).limit(limit)).all()
    return order_service.serialize_orders_batch(db, list(orders))


@router.get("/my", response_model=list[OrderOut])
def my_orders(
    response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    q: Optional[str] = Query(default=None, max_length=120),
    canteen_id: Optional[UUID] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return _load_my_orders(
        db,
        principal,
        limit,
        offset,
        order_status=status_filter,
        q=q,
        canteen_id=canteen_id,
        date_from=date_from,
        date_to=date_to,
    )


@router.get("/my-orders", response_model=list[OrderOut])
def my_orders_alias(
    response: Response,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    q: Optional[str] = Query(default=None, max_length=120),
    canteen_id: Optional[UUID] = Query(default=None),
    date_from: Optional[date] = Query(default=None),
    date_to: Optional[date] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return _load_my_orders(
        db,
        principal,
        limit,
        offset,
        order_status=status_filter,
        q=q,
        canteen_id=canteen_id,
        date_from=date_from,
        date_to=date_to,
    )


@router.post("/{order_id}/reorder")
def reorder_previous(
    order_id: UUID,
    response: Response,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return order_service.reorder_previous_order(db, order_id=order_id, user_id=principal.user.id)


class GuestOrderLookupRequest(BaseModel):
    order_number: str = Field(min_length=6, max_length=48)
    guest_contact: str = Field(min_length=5, max_length=160)


@router.post("/guest/lookup", response_model=list[OrderOut])
@limiter.limit("12/minute")
def guest_order_lookup(
    request: Request,
    payload: GuestOrderLookupRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return order_service.lookup_guest_orders(
        db, order_number=payload.order_number, guest_contact=payload.guest_contact
    )


def _staff_scoped_canteen(principal: Optional[AuthenticatedPrincipal]) -> Optional[UUID]:
    if not principal or not principal.has_role(*STAFF_ROLES):
        return None
    if principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN):
        return None
    return principal.assigned_canteen_id


@router.get("/{order_id_or_number}", response_model=OrderOut)
def get_order(
    order_id_or_number: str,
    response: Response,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    is_staff = bool(principal and principal.has_role(*STAFF_ROLES))
    return order_service.get_order_authorized(
        db,
        order_id_or_number,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        staff_canteen_id=_staff_scoped_canteen(principal),
        staff_counter_id=scoped_counter_for_principal(principal) if is_staff else None,
        guest_access_token=guest_token or x_guest_token,
    )


@router.post("/{order_id}/confirm", response_model=OrderOut)
def confirm_order_payment(
    order_id: UUID,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    """Idempotent server-side confirmation check against Razorpay / database payment state."""
    from app.services import payment_service

    is_staff = bool(principal and principal.has_role(*STAFF_ROLES))
    return payment_service.sync_razorpay_order_payment(
        db,
        order_id,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        staff_canteen_id=_staff_scoped_canteen(principal),
        guest_access_token=guest_token or x_guest_token,
    )


@router.post("/{order_id}/cancel", response_model=OrderOut)
def cancel_order(
    order_id: UUID,
    payload: OrderCancelRequest,
    response: Response,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    is_staff = bool(principal and principal.has_role(*STAFF_ROLES))
    return order_service.cancel_or_reject_order(
        db,
        order_id,
        cancellation_type="cancelled",
        reason=payload.reason,
        actor_user_id=principal.user.id if principal else None,
        finance_note=payload.finance_note,
        guest_access_token=guest_token or x_guest_token,
        is_staff=is_staff,
        staff_canteen_id=_staff_scoped_canteen(principal),
        staff_counter_id=scoped_counter_for_principal(principal) if is_staff else None,
    )
