from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.http_cache import set_private_no_store
from app.core.permissions import (
    AuthenticatedPrincipal,
    client_ip_from_request,
    require_college_owner,
)
from app.core.rate_limit import limiter
from app.schemas.auth import LoginRequest, RefreshTokenRequest, TokenResponse, UserOut
from app.schemas.common import MessageResponse
from app.services import auth_service, owner_analytics_service, security_service

router = APIRouter(prefix="/api/owner", tags=["College Owner Portal"])


# -----------------------------------------------------------------------------
# Dedicated College Owner Authentication (strictly COLLEGE_OWNER role)
# -----------------------------------------------------------------------------
@router.post("/auth/login", response_model=TokenResponse)
@limiter.limit(settings.RATE_LIMIT_AUTH_LOGIN)
def owner_login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    set_private_no_store(response)
    ip = client_ip_from_request(request)
    ua = request.headers.get("user-agent")
    security_service.assert_login_allowed(db, payload.identifier, ip_address=ip, user_agent=ua)
    try:
        res = auth_service.login_college_owner(db, payload, ip_address=ip)
    except HTTPException as exc:
        security_service.record_login_failure(
            db,
            payload.identifier,
            ip_address=ip,
            user_agent=ua,
            reason=str(exc.detail),
        )
        raise
    if res.user is not None:
        security_service.record_login_success(
            db,
            res.user.id,
            payload.identifier,
            ip_address=ip,
            user_agent=ua,
        )
    return res


@router.post("/auth/refresh", response_model=TokenResponse)
@limiter.limit("30/minute")
def owner_refresh(payload: RefreshTokenRequest, request: Request, db: Session = Depends(get_db)):
    return auth_service.refresh_user_session(
        db,
        payload.refresh_token,
        ip_address=client_ip_from_request(request),
        require_owner_only=True,
    )


@router.post("/auth/logout", response_model=MessageResponse)
def owner_logout(
    request: Request,
    principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    auth_service.logout_session(db, principal.session_id, principal.user.id, ip_address=client_ip_from_request(request))
    return MessageResponse(message="Logged out successfully")


@router.get("/auth/me", response_model=UserOut)
def owner_me(
    response: Response,
    principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return auth_service.build_user_out(db, principal.user)


# -----------------------------------------------------------------------------
# Dedicated Read-Only College Owner Analytics APIs (strictly COLLEGE_OWNER)
# -----------------------------------------------------------------------------
@router.get("/analytics/overview")
def get_owner_overview(
    response: Response,
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return owner_analytics_service.get_owner_overview(db)


@router.get("/analytics/sales")
def get_owner_sales(
    response: Response,
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return owner_analytics_service.get_owner_sales_analytics(
        db, preset=preset, start_date=start_date, end_date=end_date
    )


@router.get("/analytics/products")
def get_owner_products(
    response: Response,
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return owner_analytics_service.get_owner_products_analytics(
        db, preset=preset, start_date=start_date, end_date=end_date
    )


@router.get("/analytics/orders")
def get_owner_orders(
    response: Response,
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return owner_analytics_service.get_owner_orders_analytics(
        db, preset=preset, start_date=start_date, end_date=end_date
    )


@router.get("/analytics/payments")
def get_owner_payments(
    response: Response,
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return owner_analytics_service.get_owner_payments_analytics(
        db, preset=preset, start_date=start_date, end_date=end_date
    )


@router.get("/analytics/operations")
def get_owner_operations(
    response: Response,
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return owner_analytics_service.get_owner_operations_analytics(
        db, preset=preset, start_date=start_date, end_date=end_date
    )


@router.get("/analytics/advanced")
def get_owner_advanced(
    response: Response,
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return owner_analytics_service.get_owner_advanced_analytics(
        db, preset=preset, start_date=start_date, end_date=end_date
    )


@router.get("/analytics/export/pdf")
def export_owner_pdf(
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    pdf_bytes, filename = owner_analytics_service.export_owner_analytics_pdf(
        db, preset=preset, start_date=start_date, end_date=end_date
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/analytics/export/excel")
def export_owner_excel(
    preset: Optional[str] = Query(default=None),
    start_date: Optional[date] = Query(default=None),
    end_date: Optional[date] = Query(default=None),
    _principal: AuthenticatedPrincipal = Depends(require_college_owner),
    db: Session = Depends(get_db),
):
    xlsx_bytes, filename = owner_analytics_service.export_owner_analytics_excel(
        db, preset=preset, start_date=start_date, end_date=end_date
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
        },
    )
