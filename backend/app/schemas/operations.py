from datetime import datetime
from decimal import Decimal
from typing import Any, Optional
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.common import ORMModel
from app.schemas.order import CheckoutItemDirectIn, OrderOut


class DelayReportRequest(BaseModel):
    additional_minutes: int = Field(ge=1, le=120)
    reason: str = Field(min_length=2, max_length=255)


class ItemUnavailableRequest(BaseModel):
    is_available: bool = False
    reason: Optional[str] = Field(default="Ingredients unavailable", max_length=255)


class PickupVerifyRequest(BaseModel):
    qr_payload: Optional[str] = None
    pickup_token: Optional[str] = None
    order_number: Optional[str] = None
    canteen_id: Optional[UUID] = None
    counter_id: Optional[UUID] = None


class PickupVerifyResponse(BaseModel):
    valid: bool
    can_handover: bool
    verification_status: str = "INVALID"  # VALID | NOT_READY | EXPIRED | ALREADY_COLLECTED | INVALID | PAYMENT_FAILED | ORDER_NOT_FOUND | WRONG_COUNTER | WRONG_CANTEEN | CANCELLED
    result_code: str  # VALID_ORDER | ORDER_NOT_READY | EXPIRED | ALREADY_COLLECTED | INVALID_QR | WRONG_QR_TYPE | PAYMENT_FAILED | ORDER_NOT_FOUND | WRONG_COUNTER | WRONG_CANTEEN | CANCELLED_OR_REJECTED
    message: str
    order_id: Optional[UUID] = None
    order_number: Optional[str] = None
    pickup_token: Optional[str] = None
    order_status: Optional[str] = None
    payment_status: Optional[str] = None
    canteen_name: Optional[str] = None
    counter_id: Optional[UUID] = None
    counter_name: Optional[str] = None
    previous_handover_at: Optional[datetime] = None
    qr_expires_at: Optional[datetime] = None
    qr_extended_until: Optional[datetime] = None
    qr_extension_reason: Optional[str] = None
    is_kitchen_delayed: bool = False
    can_extend_qr: bool = False
    items: list[dict[str, Any]] = []


class PickupQRExtendRequest(BaseModel):
    additional_minutes: int = Field(default=15, ge=5, le=120)
    reason: str = Field(min_length=4, max_length=255)
    counter_id: Optional[UUID] = None


class HandoverConfirmRequest(BaseModel):
    order_id: UUID
    counter_id: Optional[UUID] = None
    verification_method: str = Field(default="qr_scan", pattern="^(qr_scan|manual_token|order_number)$")
    notes: Optional[str] = Field(default=None, max_length=255)


class HandoverRecordOut(ORMModel):
    id: UUID
    order_id: UUID
    pickup_token_id: UUID
    counter_id: UUID
    handed_over_by_user_id: UUID
    verification_method: str
    handed_over_at: datetime
    notes: Optional[str]


class TokenBoardItem(BaseModel):
    token_code: str
    counter_name: str
    order_status: str
    ready_at: Optional[datetime] = None
    order_id: Optional[UUID] = None
    order_number: Optional[str] = None
    canteen_id: Optional[UUID] = None
    canteen_name: Optional[str] = None
    sequence_number: Optional[int] = None
    item_summary: Optional[str] = None
    item_count: int = 0
    delayed_minutes: int = 0
    created_at: Optional[datetime] = None


class DigitalBoardResponse(BaseModel):
    canteen_id: Optional[UUID] = None
    canteen_name: str
    now_preparing: list[TokenBoardItem]
    ready_for_pickup: list[TokenBoardItem]
    recently_completed: list[TokenBoardItem]
    updated_at: datetime
    version: Optional[str] = None


class PublicBoardTokenItem(BaseModel):
    """Strictly PII-free token item safe for public cafeteria TV/pickup displays."""
    token_code: str
    counter_code: str
    counter_name: str
    canteen_name: str
    status: str  # PREPARING | READY | COLLECTED
    sequence_number: int = 0
    ready_at: Optional[datetime] = None
    collected_at: Optional[datetime] = None


class PublicBoardCounterColumn(BaseModel):
    counter_code: str
    counter_name: str
    canteen_name: str
    ready_tokens: list[PublicBoardTokenItem] = []
    preparing_count: int = 0


class PublicPickupBoardResponse(BaseModel):
    canteen_id: Optional[UUID] = None
    canteen_name: str
    counters: list[PublicBoardCounterColumn] = []
    ready_for_pickup: list[PublicBoardTokenItem] = []
    now_preparing: list[PublicBoardTokenItem] = []
    recently_collected: list[PublicBoardTokenItem] = []
    server_time: datetime
    version: str


class TokenBoardOrderItemDetail(BaseModel):
    id: UUID
    item_name: str
    variant_name: Optional[str] = None
    quantity: int
    prep_status: str = "PENDING"
    station_id: Optional[UUID] = None
    station_name: Optional[str] = None
    special_instructions: Optional[str] = None


class OperationalTokenCard(BaseModel):
    order_id: UUID
    order_number: str
    token_code: str
    sequence_number: int
    qr_reference: Optional[str] = None
    qr_verification_path: Optional[str] = None
    canteen_id: UUID
    canteen_name: str
    counter_id: UUID
    counter_name: str
    customer_label: str
    order_type: str
    order_channel: str
    status: str
    payment_status: str
    payment_method: str
    total_amount: Decimal
    is_priority: bool = False
    delayed_minutes: int = 0
    delay_reason: Optional[str] = None
    estimated_prep_minutes: int
    estimated_pickup_at: Optional[datetime] = None
    created_at: datetime
    confirmed_at: Optional[datetime] = None
    accepted_at: Optional[datetime] = None
    preparing_at: Optional[datetime] = None
    ready_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    items: list[TokenBoardOrderItemDetail] = []


class OperationalTokenBoardResponse(BaseModel):
    canteen_id: Optional[UUID] = None
    canteen_name: str
    new_orders: list[OperationalTokenCard]
    accepted_orders: list[OperationalTokenCard]
    preparing_orders: list[OperationalTokenCard]
    ready_for_pickup: list[OperationalTokenCard]
    completed_orders: list[OperationalTokenCard]
    counts: dict[str, int]
    updated_at: datetime
    version: str


class POSWalkInOrderRequest(BaseModel):
    canteen_id: UUID
    counter_id: Optional[UUID] = None
    customer_name: str = Field(default="Walk-in Customer", max_length=160)
    customer_phone: Optional[str] = Field(default=None, max_length=32)
    payment_method: str = Field(default="upi_pos", pattern="^(upi_pos|card_pos|cash)$")
    coupon_code: Optional[str] = None
    notes: Optional[str] = None
    items: list[CheckoutItemDirectIn] = Field(min_length=1)


class ShiftOpenRequest(BaseModel):
    canteen_id: UUID
    counter_id: Optional[UUID] = None
    opening_cash_amount: Decimal = Field(default=Decimal("0.00"), ge=0)


class ShiftCloseRequest(BaseModel):
    closing_cash_amount: Decimal = Field(ge=0)
    closing_notes: Optional[str] = None


class ShiftOut(ORMModel):
    id: UUID
    staff_user_id: UUID
    canteen_id: UUID
    counter_id: Optional[UUID]
    status: str
    opening_cash_amount: Decimal
    closing_cash_amount: Optional[Decimal]
    expected_cash_amount: Optional[Decimal]
    closed_at: Optional[datetime]
    closing_notes: Optional[str]
    shift_sales_summary: Optional[dict[str, Any]] = None
