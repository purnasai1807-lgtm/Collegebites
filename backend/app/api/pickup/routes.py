from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.http_cache import apply_etag_and_check_304, set_private_no_store
from app.core.permissions import (
    ROLE_CANTEEN_MANAGER,
    ROLE_CASHIER,
    ROLE_COLLEGE_ADMIN,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
    ROLE_SUPER_ADMIN,
    AuthenticatedPrincipal,
    enforce_canteen_scope,
    require_roles,
    scoped_canteen_for_principal,
    scoped_counter_for_principal,
)
from app.models.order import Order
from app.schemas.operations import (
    DigitalBoardResponse,
    HandoverConfirmRequest,
    HandoverRecordOut,
    OperationalTokenBoardResponse,
    PickupQRExtendRequest,
    PickupVerifyRequest,
    PickupVerifyResponse,
    PublicPickupBoardResponse,
)
from app.services import pickup_service

router = APIRouter(prefix="/pickup", tags=["QR Pickup Verification & Token Board"])

PICKUP_ROLES = (ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_CASHIER, ROLE_PICKUP_STAFF)
TOKEN_BOARD_STAFF_ROLES = (
    ROLE_SUPER_ADMIN,
    ROLE_COLLEGE_ADMIN,
    ROLE_CANTEEN_MANAGER,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
    ROLE_CASHIER,
)


@router.post("/verify", response_model=PickupVerifyResponse)
def verify_pickup(
    payload: PickupVerifyRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles(*PICKUP_ROLES)),
    db: Session = Depends(get_db),
):
    if not principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN):
        enforce_canteen_scope(principal, payload.canteen_id)
        if not payload.canteen_id:
            payload.canteen_id = principal.assigned_canteen_id
    counter_lock = scoped_counter_for_principal(principal)
    if counter_lock is not None:
        # Counter-assigned pickup staff are strictly scoped to their own counter
        payload.counter_id = counter_lock
    return pickup_service.verify_pickup(db, payload, principal.user.id)


@router.post("/handover", response_model=HandoverRecordOut)
def confirm_handover(
    payload: HandoverConfirmRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles(*PICKUP_ROLES)),
    db: Session = Depends(get_db),
):
    ord_row = db.get(Order, payload.order_id)
    if not ord_row:
        raise HTTPException(status_code=404, detail="Order not found")
    enforce_canteen_scope(principal, ord_row.canteen_id)
    counter_lock = scoped_counter_for_principal(principal)
    if counter_lock is not None:
        payload.counter_id = counter_lock
    return pickup_service.confirm_handover(db, payload, principal.user.id)


@router.post("/orders/{order_id}/extend-qr", response_model=PickupVerifyResponse)
def extend_order_qr(
    order_id: UUID,
    payload: PickupQRExtendRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles(*PICKUP_ROLES)),
    db: Session = Depends(get_db),
):
    """Authorized delay/extension endpoint for expired or kitchen-delayed Pickup QR codes."""
    ord_row = db.get(Order, order_id)
    if not ord_row:
        raise HTTPException(status_code=404, detail="Order not found")
    enforce_canteen_scope(principal, ord_row.canteen_id)
    scoped_cid = None if principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN) else principal.assigned_canteen_id
    counter_lock = scoped_counter_for_principal(principal)
    return pickup_service.extend_order_pickup_qr(
        db,
        order_id=order_id,
        payload=payload,
        staff_user_id=principal.user.id,
        scoped_canteen_id=scoped_cid,
        scoped_counter_id=counter_lock,
    )


@router.get("/public-board", response_model=PublicPickupBoardResponse)
def get_public_pickup_board(
    request: Request,
    response: Response,
    canteen_id: Optional[UUID] = Query(default=None),
    db: Session = Depends(get_db),
):
    """
    Public PII-free cafeteria pickup display for Counter 1 & Counter 2.
    Cached via Edge CDN (s-maxage=2s, swr=5s) and weak ETag (304 Not Modified)
    so 1,000+ concurrent viewers add near-zero load to PostgreSQL at ₹0.
    """
    board = pickup_service.get_public_pickup_board(db, canteen_id=canteen_id)
    not_modified = apply_etag_and_check_304(
        request,
        response,
        f"pubboard:{canteen_id or 'all'}:{board.version}",
        s_maxage=2,
        swr=5,
        max_age=0,
    )
    if not_modified is not None:
        return not_modified
    return board


@router.get("/board", response_model=DigitalBoardResponse)
def get_digital_board_all_or_filtered(
    response: Response,
    canteen_id: Optional[UUID] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles(*TOKEN_BOARD_STAFF_ROLES)),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    scoped_canteen = scoped_canteen_for_principal(principal, canteen_id)
    counter_lock = scoped_counter_for_principal(principal)
    return pickup_service.get_digital_token_board(db, scoped_canteen, counter_id=counter_lock)


@router.get("/board/{canteen_id}", response_model=DigitalBoardResponse)
def get_digital_board(
    canteen_id: UUID,
    response: Response,
    principal: AuthenticatedPrincipal = Depends(require_roles(*TOKEN_BOARD_STAFF_ROLES)),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    scoped_canteen = scoped_canteen_for_principal(principal, canteen_id)
    counter_lock = scoped_counter_for_principal(principal)
    return pickup_service.get_digital_token_board(db, scoped_canteen, counter_id=counter_lock)


@router.get("/token-board", response_model=OperationalTokenBoardResponse)
def get_operational_token_board(
    response: Response,
    canteen_id: Optional[UUID] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles(*TOKEN_BOARD_STAFF_ROLES)),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    scoped_canteen = scoped_canteen_for_principal(principal, canteen_id)
    counter_lock = scoped_counter_for_principal(principal)
    can_view_pickup_qr = principal.has_role(
        ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_PICKUP_STAFF
    )
    return pickup_service.get_operational_token_board(
        db,
        scoped_canteen,
        counter_id=counter_lock,
        include_pickup_qr_path=can_view_pickup_qr,
    )
