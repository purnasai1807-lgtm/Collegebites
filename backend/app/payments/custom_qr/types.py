"""Typed data contracts for the Custom Dynamic UPI QR provider adapter."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Optional


class CustomQRPaymentStatus(str, Enum):
    CREATED = "CREATED"
    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"
    CANCELLED = "CANCELLED"
    REFUND_PENDING = "REFUND_PENDING"
    REFUNDED = "REFUNDED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


@dataclass(frozen=True)
class ProviderAuthResult:
    authenticated: bool
    provider_name: str
    expires_at: Optional[datetime] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CreatePaymentRequest:
    merchant_reference: str
    order_id: str
    order_number: str
    amount: Decimal
    currency: str
    student_id: Optional[str] = None
    description: str = ""
    expiry_minutes: int = 10
    single_use: bool = True
    callback_url: Optional[str] = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CreatePaymentResponse:
    provider_payment_reference: str
    merchant_reference: str
    status: CustomQRPaymentStatus
    amount: Decimal
    currency: str
    merchant_id: Optional[str] = None
    expires_at: Optional[datetime] = None
    raw_sanitized: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GenerateDynamicQRRequest:
    merchant_reference: str
    merchant_attempt_reference: str
    provider_payment_reference: Optional[str]
    order_id: str
    order_number: str
    amount: Decimal
    currency: str
    expiry_minutes: int = 10
    single_use: bool = True
    description: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GenerateDynamicQRResponse:
    qr_reference: str
    provider_payment_reference: Optional[str]
    merchant_reference: str
    amount: Decimal
    currency: str
    status: CustomQRPaymentStatus
    qr_payload: Optional[str] = None
    qr_image_url: Optional[str] = None
    qr_format: str = "upi_intent"  # upi_intent | qr_image_url | base64_png | svg
    single_use: bool = True
    expires_at: Optional[datetime] = None
    merchant_id: Optional[str] = None
    raw_sanitized: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderPaymentStatusResponse:
    merchant_reference: str
    provider_payment_reference: Optional[str]
    provider_transaction_reference: Optional[str]
    status: CustomQRPaymentStatus
    amount: Decimal
    currency: str
    merchant_id: Optional[str] = None
    paid_at: Optional[datetime] = None
    failure_code: Optional[str] = None
    failure_reason: Optional[str] = None
    raw_sanitized: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WebhookRequestEnvelope:
    raw_body: bytes
    headers: dict[str, str]
    request_ip: Optional[str] = None
    received_at: Optional[datetime] = None


@dataclass(frozen=True)
class ParsedWebhookEvent:
    event_id: str
    event_type: str
    merchant_reference: Optional[str]
    provider_payment_reference: Optional[str]
    provider_transaction_reference: Optional[str]
    status: CustomQRPaymentStatus
    amount: Optional[Decimal]
    currency: Optional[str]
    merchant_id: Optional[str] = None
    event_timestamp: Optional[datetime] = None
    failure_code: Optional[str] = None
    failure_reason: Optional[str] = None
    raw_sanitized: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class InitiateRefundRequest:
    refund_reference: str
    merchant_reference: str
    provider_transaction_reference: str
    amount: Decimal
    currency: str
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderRefundResponse:
    refund_reference: str
    provider_refund_reference: Optional[str]
    status: CustomQRPaymentStatus
    amount: Decimal
    currency: str
    failure_reason: Optional[str] = None
    completed_at: Optional[datetime] = None
    raw_sanitized: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SettlementQueryRequest:
    start_date: date
    end_date: date
    cursor: Optional[str] = None
    limit: int = 100


@dataclass(frozen=True)
class SettlementRecord:
    settlement_reference: str
    settlement_date: date
    gross_amount: Decimal
    fee_amount: Decimal
    tax_amount: Decimal
    net_amount: Decimal
    currency: str
    transaction_count: int
    status: str
    utr_reference: Optional[str] = None
    details_sanitized: dict[str, Any] = field(default_factory=dict)

