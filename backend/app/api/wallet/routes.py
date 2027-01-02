from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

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
from app.core.security import verify_password
from app.integrations.razorpay_client import razorpay_gateway
from app.schemas.wallet import (
    PendingRefundResolveIn,
    WalletOut,
    WalletTopupCreateIn,
    WalletTopupOut,
    WalletTopupVerifyIn,
    WalletTransactionOut,
)
from app.services import refund_service, wallet_service

router = APIRouter(tags=["Wallet & Exception Refunds"])


@router.get("/wallet", response_model=WalletOut)
def get_my_wallet(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    wallet = wallet_service.get_or_create_wallet(db, principal.user.id)
    db.commit()
    db.refresh(wallet)
    return WalletOut(
        id=wallet.id,
        user_id=wallet.user_id,
        balance=wallet.balance,
        currency=wallet.currency,
        spend_only=True,
        withdrawal_allowed=False,
        updated_at=wallet.updated_at,
    )


@router.get("/wallet/transactions", response_model=list[WalletTransactionOut])
def get_my_wallet_transactions(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    return wallet_service.list_wallet_transactions(
        db, user_id=principal.user.id, limit=limit, offset=offset
    )


@router.post("/wallet/topups", response_model=WalletTopupOut, status_code=201)
def create_wallet_topup(
    payload: WalletTopupCreateIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    topup = wallet_service.create_razorpay_topup(
        db, user_id=principal.user.id, amount=payload.amount
    )
    out = WalletTopupOut.model_validate(topup)
    out.razorpay_key_id = razorpay_gateway.public_key_id
    return out


@router.post("/wallet/topups/verify")
def verify_wallet_topup(
    payload: WalletTopupVerifyIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    wallet, topup = wallet_service.verify_razorpay_topup(
        db,
        topup_id=payload.topup_id,
        user_id=principal.user.id,
        razorpay_order_id=payload.razorpay_order_id,
        razorpay_payment_id=payload.razorpay_payment_id,
        razorpay_signature=payload.razorpay_signature,
    )
    topup_out = WalletTopupOut.model_validate(topup)
    topup_out.razorpay_key_id = razorpay_gateway.public_key_id
    wallet_out = WalletOut(
        id=wallet.id,
        user_id=wallet.user_id,
        balance=wallet.balance,
        currency=wallet.currency,
        spend_only=True,
        withdrawal_allowed=False,
        updated_at=wallet.updated_at,
    )
    return {"wallet": wallet_out, "topup": topup_out}


class DoubleVerifiedTopupRefundIn(BaseModel):
    confirm_checked: bool
    confirmation_text: str = Field(min_length=1, max_length=24)
    password: str = Field(min_length=1, max_length=200)
    reason: str = Field(default="Customer double-verified unspent top-up refund", max_length=200)


@router.get("/wallet/refundable-sources")
def get_my_refundable_sources(
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    return wallet_service.list_refundable_wallet_sources(db, user_id=principal.user.id)


@router.post("/wallet/topups/{topup_id}/refund")
def refund_my_wallet_topup(
    topup_id: UUID,
    payload: DoubleVerifiedTopupRefundIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    if not payload.confirm_checked:
        raise HTTPException(status_code=400, detail="Please tick the confirmation checkbox to proceed.")
    if payload.confirmation_text.strip().upper() != "REFUND":
        raise HTTPException(status_code=400, detail="Type REFUND exactly to confirm this automatic refund.")
    if not verify_password(payload.password, principal.user.password_hash):
        raise HTTPException(status_code=403, detail="Account password verification failed. Refund cancelled.")
    return wallet_service.auto_refund_wallet_topup(
        db,
        topup_id=topup_id,
        user_id=principal.user.id,
        reason=payload.reason,
    )


@router.post("/wallet/topups/{topup_id}/sync-refund")
def sync_my_wallet_topup_refund(
    topup_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    return wallet_service.sync_wallet_topup_refund(
        db,
        topup_id=topup_id,
        user_id=principal.user.id,
    )


@router.post("/wallet/credits/{refund_id}/refund-to-source")
def refund_my_wallet_credit_to_source(
    refund_id: UUID,
    payload: DoubleVerifiedTopupRefundIn,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    if not payload.confirm_checked:
        raise HTTPException(status_code=400, detail="Please tick the confirmation checkbox to proceed.")
    if payload.confirmation_text.strip().upper() != "REFUND":
        raise HTTPException(status_code=400, detail="Type REFUND exactly to confirm this automatic refund.")
    if not verify_password(payload.password, principal.user.password_hash):
        raise HTTPException(status_code=403, detail="Account password verification failed. Refund cancelled.")
    return wallet_service.auto_refund_wallet_credit_to_source(
        db,
        refund_id=refund_id,
        user_id=principal.user.id,
        reason=payload.reason,
    )


@router.get("/admin/pending-refunds")
def admin_list_pending_refunds(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=100, ge=1, le=500),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    return refund_service.list_pending_refunds(db, status_filter=status_filter, limit=limit)


@router.post("/admin/pending-refunds/{refund_id}/resolve")
def admin_resolve_pending_refund(
    refund_id: UUID,
    payload: PendingRefundResolveIn,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)
    ),
    db: Session = Depends(get_db),
):
    from fastapi import HTTPException
    from app.models.order import Order
    from app.models.wallet import PendingRefund

    pr_check = db.get(PendingRefund, refund_id)
    if pr_check is None:
        raise HTTPException(status_code=404, detail="Pending refund record not found")
    ord_check = db.get(Order, pr_check.order_id)
    if ord_check is not None:
        enforce_canteen_scope(principal, ord_check.canteen_id)
    pr = refund_service.resolve_pending_refund(
        db,
        refund_id=refund_id,
        actor_user_id=principal.user.id,
        resolution_notes=payload.resolution_notes,
        provider_refund_id=payload.provider_refund_id,
    )
    return {
        "id": str(pr.id),
        "order_id": str(pr.order_id),
        "status": pr.status,
        "provider_refund_id": pr.provider_refund_id,
        "resolution_notes": pr.resolution_notes,
        "resolved_at": pr.resolved_at.isoformat() if pr.resolved_at else None,
    }
