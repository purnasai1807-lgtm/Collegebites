from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel


class WalletOut(ORMModel):
    id: UUID
    user_id: UUID
    balance: Decimal
    currency: str
    spend_only: bool = True
    withdrawal_allowed: bool = False
    updated_at: datetime


class WalletTransactionOut(ORMModel):
    id: UUID
    wallet_id: UUID
    user_id: UUID
    entry_type: str
    direction: str
    amount: Decimal
    balance_before: Optional[Decimal] = None
    balance_after: Decimal
    status: str = "COMPLETED"
    reference: str
    order_id: Optional[UUID] = None
    payment_id: Optional[UUID] = None
    description: Optional[str] = None
    metadata_json: Optional[dict[str, Any]] = None
    created_at: datetime


class WalletTopupCreateIn(BaseModel):
    amount: Decimal = Field(gt=Decimal("0.00"), le=Decimal("50000.00"))


class WalletTopupOut(ORMModel):
    id: UUID
    wallet_id: UUID
    user_id: UUID
    amount: Decimal
    currency: str
    provider: str
    razorpay_order_id: str
    razorpay_payment_id: Optional[str] = None
    razorpay_key_id: Optional[str] = None
    status: str
    failure_reason: Optional[str] = None
    confirmed_at: Optional[datetime] = None
    created_at: datetime


class WalletTopupVerifyIn(BaseModel):
    topup_id: UUID
    razorpay_order_id: str = Field(min_length=4, max_length=120)
    razorpay_payment_id: str = Field(min_length=4, max_length=120)
    razorpay_signature: str = Field(min_length=8, max_length=256)


class PendingRefundOut(ORMModel):
    id: UUID
    order_id: UUID
    order_number: Optional[str] = None
    payment_id: Optional[UUID] = None
    custom_qr_payment_id: Optional[UUID] = None
    user_id: Optional[UUID] = None
    amount: Decimal
    currency: str
    refund_reason_code: str
    refund_method: str
    status: str
    idempotency_key: str
    provider_refund_id: Optional[str] = None
    reason: Optional[str] = None
    error_detail: Optional[str] = None
    resolution_notes: Optional[str] = None
    resolved_by_user_id: Optional[UUID] = None
    resolved_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class PendingRefundResolveIn(BaseModel):
    resolution_notes: str = Field(min_length=3, max_length=500)
    provider_refund_id: Optional[str] = Field(default=None, max_length=120)
    status: str = Field(default="COMPLETED", pattern="^(COMPLETED)$")
