from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.http_cache import apply_etag_and_check_304
from app.core.permissions import (
    ROLE_CANTEEN_MANAGER,
    ROLE_CASHIER,
    ROLE_COLLEGE_ADMIN,
    ROLE_SUPER_ADMIN,
    AuthenticatedPrincipal,
    client_ip_from_request,
    enforce_canteen_scope,
    get_current_principal,
    get_optional_principal,
    require_roles,
    scoped_canteen_for_principal,
)
from app.integrations.razorpay_client import razorpay_gateway
from app.models.order import Order
from app.models.payment import Payment, PaymentReconciliation
from app.schemas.order import OrderOut
from app.schemas.payment import (
    AutoReconcileRequest,
    CounterPaymentCollectRequest,
    PaymentOut,
    RazorpayFailureRequest,
    RazorpayVerifyRequest,
    ReconcileRequest,
    ReconciliationOut,
)
from app.services import payment_service, reconciliation_service

router = APIRouter(
    prefix="/payments",
    tags=["Payments (No Cancellation Refunds • Auto Refund on Oversell/Rejection)"],
)


@router.get("/razorpay/config")
def razorpay_config(request: Request, response: Response):
    """Return non-sensitive Razorpay client configuration (never exposes secret or webhook keys)."""
    data = {
        "key_id": razorpay_gateway.public_key_id,
        "configured": razorpay_gateway.is_configured,
        "live_api_enabled": razorpay_gateway.use_live_api,
    }
    not_mod = apply_etag_and_check_304(request, response, data, s_maxage=3600, swr=86400, max_age=300)
    if not_mod is not None:
        return not_mod
    return data


@router.post("/razorpay/verify", response_model=OrderOut)
def verify_razorpay(
    payload: RazorpayVerifyRequest,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    return payment_service.verify_razorpay_checkout_payment(
        db,
        payload,
        actor_user_id=principal.user.id if principal else None,
        guest_access_token=guest_token or x_guest_token,
    )


@router.post("/razorpay/sync/{order_id}", response_model=OrderOut)
def sync_razorpay_payment(
    order_id: UUID,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    is_staff = bool(principal and principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_CASHIER))
    staff_cid = None if (not is_staff or principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)) else principal.assigned_canteen_id
    return payment_service.sync_razorpay_order_payment(
        db,
        order_id,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        staff_canteen_id=staff_cid,
        guest_access_token=guest_token or x_guest_token,
    )


@router.post("/razorpay/fail", response_model=OrderOut)
def fail_razorpay(
    payload: RazorpayFailureRequest,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    is_staff = bool(principal and principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_CASHIER))
    staff_cid = None if (not is_staff or principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)) else principal.assigned_canteen_id
    return payment_service.record_razorpay_failure(
        db,
        payload,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        staff_canteen_id=staff_cid,
        guest_access_token=guest_token or x_guest_token,
    )


@router.post("/razorpay/webhook")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
):
    raw_body = await request.body()
    return payment_service.handle_razorpay_webhook(db, raw_body, x_razorpay_signature)


class RetryPaymentRequest(BaseModel):
    payment_method: str = Field(default="razorpay", pattern="^razorpay$")


@router.post("/retry/{order_id}", response_model=OrderOut)
def retry_payment(
    order_id: UUID,
    payload: Optional[RetryPaymentRequest] = None,
    guest_token: Optional[str] = Query(default=None),
    x_guest_token: Optional[str] = Header(default=None),
    principal: Optional[AuthenticatedPrincipal] = Depends(get_optional_principal),
    db: Session = Depends(get_db),
):
    is_staff = bool(principal and principal.has_role(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_CASHIER))
    method = payload.payment_method if payload else "razorpay"
    return payment_service.retry_online_payment(
        db,
        order_id,
        method,
        user_id=principal.user.id if principal else None,
        is_staff=is_staff,
        guest_access_token=guest_token or x_guest_token,
    )


class SplitPaymentRequest(BaseModel):
    wallet_amount: Optional[float] = Field(default=None, gt=0)


@router.post("/wallet/pay/{order_id}", response_model=OrderOut)
def pay_with_wallet(
    order_id: UUID,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    return payment_service.pay_order_with_wallet(db, order_id=order_id, user_id=principal.user.id)


@router.post("/split/pay/{order_id}", response_model=OrderOut)
def pay_with_wallet_razorpay_split(
    order_id: UUID,
    payload: Optional[SplitPaymentRequest] = None,
    principal: AuthenticatedPrincipal = Depends(get_current_principal),
    db: Session = Depends(get_db),
):
    from decimal import Decimal

    wallet_amt = Decimal(str(payload.wallet_amount)) if (payload and payload.wallet_amount is not None) else None
    return payment_service.initiate_split_payment(
        db,
        order_id=order_id,
        user_id=principal.user.id,
        wallet_amount=wallet_amt,
    )


@router.post("/counter/collect", response_model=OrderOut)
def collect_counter_payment(
    payload: CounterPaymentCollectRequest,
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_CASHIER)
    ),
    db: Session = Depends(get_db),
):
    ord_row = db.get(Order, payload.order_id)
    if ord_row:
        enforce_canteen_scope(principal, ord_row.canteen_id)
    return payment_service.collect_counter_payment(db, payload, principal.user.id)


@router.get("", response_model=list[PaymentOut])
def list_payments(
    status: Optional[str] = Query(default=None),
    canteen_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    principal: AuthenticatedPrincipal = Depends(
        require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER, ROLE_CASHIER)
    ),
    db: Session = Depends(get_db),
):
    scoped_cid = scoped_canteen_for_principal(principal, canteen_id)
    stmt = select(Payment).order_by(Payment.created_at.desc()).limit(limit)
    if scoped_cid:
        stmt = stmt.join(Order, Order.id == Payment.order_id).where(Order.canteen_id == scoped_cid)
    if status:
        stmt = stmt.where(Payment.status == status)
    return list(db.scalars(stmt).all())


@router.post("/reconcile", response_model=ReconciliationOut)
def reconcile_payment(
    payload: ReconcileRequest,
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)),
    db: Session = Depends(get_db),
):
    return payment_service.reconcile_payment(db, payload, principal.user.id)


@router.get("/reconciliations", response_model=list[ReconciliationOut])
def list_reconciliations(
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)),
    db: Session = Depends(get_db),
):
    return list(db.scalars(select(PaymentReconciliation).order_by(PaymentReconciliation.created_at.desc()).limit(200)).all())


@router.post("/reconciliations/auto-run")
def run_auto_reconciliation_endpoint(
    payload: AutoReconcileRequest,
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)),
    db: Session = Depends(get_db),
):
    return reconciliation_service.run_auto_reconciliation(
        db,
        canteen_id=payload.canteen_id,
        trigger="manual",
        actor_user_id=principal.user.id,
        fetch_gateway=payload.fetch_gateway,
        ip_address=client_ip_from_request(request),
    )


@router.get("/reconciliations/dashboard")
def reconciliation_dashboard(
    canteen_id: Optional[UUID] = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)),
    db: Session = Depends(get_db),
):
    scoped_cid = scoped_canteen_for_principal(principal, canteen_id)
    return reconciliation_service.get_reconciliation_dashboard(db, canteen_id=scoped_cid, days=days)


@router.get("/reconciliations/ledger")
def reconciliation_ledger(
    canteen_id: Optional[UUID] = Query(default=None),
    gateway: Optional[str] = Query(default=None),
    payment_status: Optional[str] = Query(default=None),
    reconciliation_status: Optional[str] = Query(default=None),
    discrepancy_type: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)),
    db: Session = Depends(get_db),
):
    scoped_cid = scoped_canteen_for_principal(principal, canteen_id)
    return reconciliation_service.list_reconciliation_ledger(
        db,
        canteen_id=scoped_cid,
        gateway=gateway,
        payment_status=payment_status,
        reconciliation_status=reconciliation_status,
        discrepancy_type=discrepancy_type,
        search=search,
        start_date=start_date,
        end_date=end_date,
        limit=limit,
        offset=offset,
    )


@router.get("/webhooks")
def list_webhook_events_endpoint(
    provider: Optional[str] = Query(default=None),
    signature_verified: Optional[bool] = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN)),
    db: Session = Depends(get_db),
):
    return reconciliation_service.list_webhook_events(db, provider=provider, signature_verified=signature_verified, limit=limit)


@router.get("/{payment_id}/transactions")
def get_payment_transactions_endpoint(
    payment_id: UUID,
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)),
    db: Session = Depends(get_db),
):
    pay = db.get(Payment, payment_id)
    if pay:
        ord_row = db.get(Order, pay.order_id)
        if ord_row:
            enforce_canteen_scope(principal, ord_row.canteen_id)
    return reconciliation_service.list_payment_transactions(db, payment_id)


@router.get("/reconciliations/export/csv")
def export_reconciliation_csv_endpoint(
    canteen_id: Optional[UUID] = Query(default=None),
    gateway: Optional[str] = Query(default=None),
    reconciliation_status: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)),
    db: Session = Depends(get_db),
):
    scoped_cid = scoped_canteen_for_principal(principal, canteen_id)
    csv_text = reconciliation_service.export_reconciliation_csv(
        db,
        canteen_id=scoped_cid,
        gateway=gateway,
        reconciliation_status=reconciliation_status,
        start_date=start_date,
        end_date=end_date,
    )
    return Response(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="collegebites-reconciliation.csv"'},
    )


@router.get("/reconciliations/export/xlsx")
def export_reconciliation_xlsx_endpoint(
    canteen_id: Optional[UUID] = Query(default=None),
    gateway: Optional[str] = Query(default=None),
    reconciliation_status: Optional[str] = Query(default=None),
    start_date: Optional[str] = Query(default=None),
    end_date: Optional[str] = Query(default=None),
    principal: AuthenticatedPrincipal = Depends(require_roles(ROLE_SUPER_ADMIN, ROLE_COLLEGE_ADMIN, ROLE_CANTEEN_MANAGER)),
    db: Session = Depends(get_db),
):
    scoped_cid = scoped_canteen_for_principal(principal, canteen_id)
    xlsx_bytes = reconciliation_service.export_reconciliation_xlsx(
        db,
        canteen_id=scoped_cid,
        gateway=gateway,
        reconciliation_status=reconciliation_status,
        start_date=start_date,
        end_date=end_date,
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="collegebites-reconciliation.xlsx"'},
    )
