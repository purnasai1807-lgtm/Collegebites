from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.http_cache import set_private_no_store
from app.core.permissions import (
    ROLE_CANTEEN_MANAGER,
    ROLE_CASHIER,
    ROLE_COLLEGE_ADMIN,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
    ROLE_SUPER_ADMIN,
    AuthenticatedPrincipal,
    require_roles,
    scoped_canteen_for_principal,
)
from app.services import offline_sync_service

router = APIRouter(prefix="/sync", tags=["Offline Sync & Connectivity"])

SYNC_STAFF_ROLES = (
    ROLE_SUPER_ADMIN,
    ROLE_COLLEGE_ADMIN,
    ROLE_CANTEEN_MANAGER,
    ROLE_KITCHEN_STAFF,
    ROLE_PICKUP_STAFF,
    ROLE_CASHIER,
)


class JournalEntryIn(BaseModel):
    local_reference: str = Field(min_length=3, max_length=160)
    record_type: str = Field(min_length=2, max_length=48)
    client_timestamp: Optional[str] = Field(default=None, max_length=64)
    payload: dict[str, Any] = Field(default_factory=dict)


class JournalBatchSyncRequest(BaseModel):
    authority_id: str = Field(min_length=2, max_length=120)
    entries: list[JournalEntryIn] = Field(default_factory=list, max_length=100)


@router.get("/ping")
def sync_ping(response: Response, db: Session = Depends(get_db)):
    """Lightweight uncached probe for Web/Android 3-state connectivity detection."""
    set_private_no_store(response)
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "connected" if db_ok else "error",
        "service": settings.APP_NAME,
        "environment": settings.ENVIRONMENT,
        "local_network_capable": True,
        "server_time": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/journal/batch")
def sync_journal_batch(
    payload: JournalBatchSyncRequest,
    response: Response,
    principal: AuthenticatedPrincipal = Depends(require_roles(*SYNC_STAFF_ROLES)),
    db: Session = Depends(get_db),
):
    """Idempotently synchronize queued offline staff mutations using server-authoritative rules."""
    set_private_no_store(response)
    scoped_cid = scoped_canteen_for_principal(principal, None)
    return offline_sync_service.sync_journal_batch(
        db,
        authority_id=payload.authority_id,
        entries=[e.model_dump() for e in payload.entries],
        actor_user_id=principal.user.id,
        scoped_canteen_id=scoped_cid,
    )


@router.get("/journal")
def list_sync_journal(
    response: Response,
    authority_id: Optional[str] = Query(default=None, max_length=120),
    status: Optional[str] = Query(default=None, pattern="^(pending|synced|conflict)$"),
    limit: int = Query(default=100, ge=1, le=200),
    principal: AuthenticatedPrincipal = Depends(require_roles(*SYNC_STAFF_ROLES)),
    db: Session = Depends(get_db),
):
    set_private_no_store(response)
    return offline_sync_service.list_journal_entries(
        db,
        authority_id=authority_id,
        status=status,
        limit=limit,
    )
