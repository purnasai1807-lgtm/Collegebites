"""Abstract provider adapter interface for Custom Dynamic UPI QR + safe unconfigured default.

Concrete provider classes MUST be implemented strictly against the selected provider's
official API documentation. Never fabricate API endpoints, authentication schemes,
or webhook signature algorithms.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from abc import ABC, abstractmethod
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import uuid4

from app.core.config import settings
from app.payments.custom_qr.configuration import evaluate_custom_qr_configuration, is_mock_provider_permitted
from app.payments.custom_qr.errors import (
    CustomQRDisabledError,
    CustomQRMissingCredentialsError,
    CustomQRProviderNotImplementedError,
    CustomQRRefundUnavailableError,
)
from app.payments.custom_qr.types import (
    CreatePaymentRequest,
    CreatePaymentResponse,
    CustomQRPaymentStatus,
    GenerateDynamicQRRequest,
    GenerateDynamicQRResponse,
    InitiateRefundRequest,
    ParsedWebhookEvent,
    ProviderAuthResult,
    ProviderPaymentStatusResponse,
    ProviderRefundResponse,
    SettlementQueryRequest,
    SettlementRecord,
    WebhookRequestEnvelope,
)


class CustomQRProvider(ABC):
    """Exact 12-method provider adapter contract for any dynamic UPI QR gateway/bank API."""

    provider_name: str = "unconfigured"
    supports_refunds: bool = False
    supports_single_use: bool = True

    @abstractmethod
    def authenticate(self) -> ProviderAuthResult:
        """Obtain or verify provider API authentication token/session."""

    @abstractmethod
    def create_payment(self, request: CreatePaymentRequest) -> CreatePaymentResponse:
        """Create a backend payment intent/order at the provider."""

    @abstractmethod
    def generate_dynamic_qr(self, request: GenerateDynamicQRRequest) -> GenerateDynamicQRResponse:
        """Generate an order-specific fixed-amount dynamic UPI QR code."""

    @abstractmethod
    def fetch_payment_status(self, reference: str) -> ProviderPaymentStatusResponse:
        """Fetch authoritative payment status from the provider status API."""

    @abstractmethod
    def verify_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        """Verify payment completion, amount, currency, and transaction reference."""

    @abstractmethod
    def verify_webhook(self, request: WebhookRequestEnvelope) -> bool:
        """Verify authenticity and signature of an incoming webhook callback."""

    @abstractmethod
    def process_webhook(self, request: WebhookRequestEnvelope) -> ParsedWebhookEvent:
        """Parse and validate a verified webhook payload into a typed event."""

    @abstractmethod
    def expire_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        """Expire or cancel an open dynamic QR payment at the provider."""

    @abstractmethod
    def initiate_refund(self, request: InitiateRefundRequest) -> ProviderRefundResponse:
        """Initiate a refund (only when supported and enabled by the provider)."""

    @abstractmethod
    def fetch_refund_status(self, reference: str) -> ProviderRefundResponse:
        """Fetch authoritative refund status from the provider."""

    @abstractmethod
    def fetch_settlement_details(self, request: SettlementQueryRequest) -> list[SettlementRecord]:
        """Fetch bank/gateway settlement batch records for reconciliation."""

    @abstractmethod
    def reconcile_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        """Reconcile a payment directly against the provider's authoritative record."""


class UnconfiguredCustomQRProvider(CustomQRProvider):
    """Fail-closed default adapter used until official provider documentation and credentials arrive."""

    provider_name = "unconfigured"
    supports_refunds = False
    supports_single_use = True

    def _raise_not_ready(self) -> None:
        cfg_status = evaluate_custom_qr_configuration(settings)
        if not cfg_status.enabled:
            raise CustomQRDisabledError()
        if not cfg_status.credentials_configured or not cfg_status.webhook_secret_configured or not cfg_status.endpoints_configured:
            raise CustomQRMissingCredentialsError(missing_fields=cfg_status.missing_fields)
        raise CustomQRProviderNotImplementedError()

    def authenticate(self) -> ProviderAuthResult:
        self._raise_not_ready()

    def create_payment(self, request: CreatePaymentRequest) -> CreatePaymentResponse:
        self._raise_not_ready()

    def generate_dynamic_qr(self, request: GenerateDynamicQRRequest) -> GenerateDynamicQRResponse:
        self._raise_not_ready()

    def fetch_payment_status(self, reference: str) -> ProviderPaymentStatusResponse:
        self._raise_not_ready()

    def verify_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        self._raise_not_ready()

    def verify_webhook(self, request: WebhookRequestEnvelope) -> bool:
        return False

    def process_webhook(self, request: WebhookRequestEnvelope) -> ParsedWebhookEvent:
        self._raise_not_ready()

    def expire_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        self._raise_not_ready()

    def initiate_refund(self, request: InitiateRefundRequest) -> ProviderRefundResponse:
        raise CustomQRRefundUnavailableError()

    def fetch_refund_status(self, reference: str) -> ProviderRefundResponse:
        raise CustomQRRefundUnavailableError()

    def fetch_settlement_details(self, request: SettlementQueryRequest) -> list[SettlementRecord]:
        self._raise_not_ready()

    def reconcile_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        self._raise_not_ready()


class DevTestMockCustomQRProvider(CustomQRProvider):
    """STRICTLY DEVELOPMENT/TEST-ONLY in-memory mock adapter.

    Blocked unconditionally in production and staging environments.
    Never produces real financial transfers; exists solely for automated tests.
    """

    provider_name = "dev_mock"
    supports_refunds = True
    supports_single_use = True

    def __init__(self, *, webhook_secret: str = "dev-test-custom-qr-webhook-secret", merchant_id: str = "TEST_MERCHANT") -> None:
        if not is_mock_provider_permitted(settings):
            raise RuntimeError("DevTestMockCustomQRProvider is strictly forbidden outside development/test environments.")
        self.webhook_secret = webhook_secret
        self.merchant_id = merchant_id
        self._payments: dict[str, dict] = {}
        self._refunds: dict[str, dict] = {}

    def sign_webhook_body(self, raw_body: bytes) -> str:
        return hmac.new(self.webhook_secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    def set_mock_payment_outcome(
        self,
        merchant_reference: str,
        *,
        status: CustomQRPaymentStatus,
        provider_transaction_reference: Optional[str] = None,
        amount: Optional[Decimal] = None,
        currency: Optional[str] = None,
        merchant_id: Optional[str] = None,
        failure_reason: Optional[str] = None,
    ) -> None:
        rec = self._payments.setdefault(
            merchant_reference,
            {
                "merchant_reference": merchant_reference,
                "provider_payment_reference": f"mckpay_{uuid4().hex[:12]}",
                "amount": amount or Decimal("0.00"),
                "currency": currency or "INR",
                "merchant_id": merchant_id or self.merchant_id,
            },
        )
        rec["status"] = status
        if provider_transaction_reference:
            rec["provider_transaction_reference"] = provider_transaction_reference
        elif status == CustomQRPaymentStatus.SUCCESS and not rec.get("provider_transaction_reference"):
            rec["provider_transaction_reference"] = f"mcktx_{uuid4().hex[:14]}"
        if amount is not None:
            rec["amount"] = amount
        if currency is not None:
            rec["currency"] = currency
        if merchant_id is not None:
            rec["merchant_id"] = merchant_id
        if failure_reason:
            rec["failure_reason"] = failure_reason
        if status == CustomQRPaymentStatus.SUCCESS:
            rec["paid_at"] = datetime.now(timezone.utc)

    def authenticate(self) -> ProviderAuthResult:
        return ProviderAuthResult(
            authenticated=True,
            provider_name=self.provider_name,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            metadata={"mode": "dev_test_only"},
        )

    def create_payment(self, request: CreatePaymentRequest) -> CreatePaymentResponse:
        prov_ref = f"mckpay_{uuid4().hex[:14]}"
        exp = datetime.now(timezone.utc) + timedelta(minutes=request.expiry_minutes)
        self._payments[request.merchant_reference] = {
            "merchant_reference": request.merchant_reference,
            "provider_payment_reference": prov_ref,
            "provider_transaction_reference": None,
            "status": CustomQRPaymentStatus.PENDING,
            "amount": request.amount,
            "currency": request.currency,
            "merchant_id": self.merchant_id,
            "expires_at": exp,
        }
        return CreatePaymentResponse(
            provider_payment_reference=prov_ref,
            merchant_reference=request.merchant_reference,
            status=CustomQRPaymentStatus.PENDING,
            amount=request.amount,
            currency=request.currency,
            merchant_id=self.merchant_id,
            expires_at=exp,
            raw_sanitized={"mock": True, "provider_payment_reference": prov_ref},
        )

    def generate_dynamic_qr(self, request: GenerateDynamicQRRequest) -> GenerateDynamicQRResponse:
        qr_ref = f"mckqr_{uuid4().hex[:14]}"
        exp = datetime.now(timezone.utc) + timedelta(minutes=request.expiry_minutes)
        rec = self._payments.setdefault(
            request.merchant_reference,
            {
                "merchant_reference": request.merchant_reference,
                "provider_payment_reference": request.provider_payment_reference or f"mckpay_{uuid4().hex[:12]}",
                "amount": request.amount,
                "currency": request.currency,
                "merchant_id": self.merchant_id,
            },
        )
        rec["status"] = CustomQRPaymentStatus.PENDING
        rec["qr_reference"] = qr_ref
        rec["expires_at"] = exp
        payload = f"upi://pay?pa=mocktest@upi&pn=CampusBiteTest&tr={request.merchant_attempt_reference}&am={request.amount:.2f}&cu={request.currency}"
        return GenerateDynamicQRResponse(
            qr_reference=qr_ref,
            provider_payment_reference=rec["provider_payment_reference"],
            merchant_reference=request.merchant_reference,
            amount=request.amount,
            currency=request.currency,
            status=CustomQRPaymentStatus.PENDING,
            qr_payload=payload,
            qr_image_url=None,
            qr_format="upi_intent",
            single_use=request.single_use,
            expires_at=exp,
            merchant_id=self.merchant_id,
            raw_sanitized={"mock": True, "qr_reference": qr_ref},
        )

    def fetch_payment_status(self, reference: str) -> ProviderPaymentStatusResponse:
        rec = self._payments.get(reference) or next(
            (v for v in self._payments.values() if v.get("provider_payment_reference") == reference or v.get("qr_reference") == reference),
            None,
        )
        if not rec:
            return ProviderPaymentStatusResponse(
                merchant_reference=reference,
                provider_payment_reference=None,
                provider_transaction_reference=None,
                status=CustomQRPaymentStatus.PENDING,
                amount=Decimal("0.00"),
                currency="INR",
                merchant_id=self.merchant_id,
                raw_sanitized={"mock": True, "found": False},
            )
        return ProviderPaymentStatusResponse(
            merchant_reference=rec["merchant_reference"],
            provider_payment_reference=rec.get("provider_payment_reference"),
            provider_transaction_reference=rec.get("provider_transaction_reference"),
            status=rec.get("status", CustomQRPaymentStatus.PENDING),
            amount=Decimal(str(rec["amount"])),
            currency=rec["currency"],
            merchant_id=rec.get("merchant_id"),
            paid_at=rec.get("paid_at"),
            failure_reason=rec.get("failure_reason"),
            raw_sanitized={"mock": True, "status": rec.get("status", CustomQRPaymentStatus.PENDING).value},
        )

    def verify_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        return self.fetch_payment_status(reference)

    def verify_webhook(self, request: WebhookRequestEnvelope) -> bool:
        hdrs = {k.lower(): v for k, v in request.headers.items()}
        sig = hdrs.get("x-custom-qr-signature") or hdrs.get("x-webhook-signature") or ""
        if not sig:
            return False
        expected = self.sign_webhook_body(request.raw_body)
        return hmac.compare_digest(sig.strip().lower(), expected.lower())

    def process_webhook(self, request: WebhookRequestEnvelope) -> ParsedWebhookEvent:
        data = json.loads(request.raw_body.decode("utf-8"))
        st_raw = str(data.get("status") or "PENDING").upper()
        st = CustomQRPaymentStatus(st_raw) if st_raw in CustomQRPaymentStatus._value2member_map_ else CustomQRPaymentStatus.PENDING
        amt = Decimal(str(data["amount"])) if data.get("amount") is not None else None
        return ParsedWebhookEvent(
            event_id=str(data["event_id"]),
            event_type=str(data.get("event_type") or "payment.status"),
            merchant_reference=data.get("merchant_reference"),
            provider_payment_reference=data.get("provider_payment_reference"),
            provider_transaction_reference=data.get("provider_transaction_reference"),
            status=st,
            amount=amt,
            currency=data.get("currency"),
            merchant_id=data.get("merchant_id"),
            failure_code=data.get("failure_code"),
            failure_reason=data.get("failure_reason"),
            raw_sanitized={"mock": True, "event_id": data["event_id"], "status": st.value},
        )

    def expire_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        rec = self._payments.get(reference)
        if rec and rec.get("status") in (CustomQRPaymentStatus.CREATED, CustomQRPaymentStatus.PENDING):
            rec["status"] = CustomQRPaymentStatus.EXPIRED
        return self.fetch_payment_status(reference)

    def initiate_refund(self, request: InitiateRefundRequest) -> ProviderRefundResponse:
        pref = f"mckref_{uuid4().hex[:12]}"
        self._refunds[request.refund_reference] = {
            "provider_refund_reference": pref,
            "status": CustomQRPaymentStatus.REFUNDED,
            "amount": request.amount,
            "currency": request.currency,
            "completed_at": datetime.now(timezone.utc),
        }
        return ProviderRefundResponse(
            refund_reference=request.refund_reference,
            provider_refund_reference=pref,
            status=CustomQRPaymentStatus.REFUNDED,
            amount=request.amount,
            currency=request.currency,
            completed_at=datetime.now(timezone.utc),
            raw_sanitized={"mock": True, "provider_refund_reference": pref},
        )

    def fetch_refund_status(self, reference: str) -> ProviderRefundResponse:
        rec = self._refunds.get(reference)
        if not rec:
            raise CustomQRRefundUnavailableError("Mock refund record not found.")
        return ProviderRefundResponse(
            refund_reference=reference,
            provider_refund_reference=rec["provider_refund_reference"],
            status=rec["status"],
            amount=rec["amount"],
            currency=rec["currency"],
            completed_at=rec.get("completed_at"),
            raw_sanitized={"mock": True},
        )

    def fetch_settlement_details(self, request: SettlementQueryRequest) -> list[SettlementRecord]:
        return []

    def reconcile_payment(self, reference: str) -> ProviderPaymentStatusResponse:
        return self.fetch_payment_status(reference)


_ACTIVE_PROVIDER_OVERRIDE: Optional[CustomQRProvider] = None


def set_custom_qr_provider_override(provider: Optional[CustomQRProvider]) -> None:
    """Allow automated tests to inject a mock provider cleanly (refuses in production)."""
    global _ACTIVE_PROVIDER_OVERRIDE
    if provider is not None and settings.is_production:
        raise RuntimeError("Provider overrides are forbidden in production.")
    _ACTIVE_PROVIDER_OVERRIDE = provider


def get_custom_qr_provider() -> CustomQRProvider:
    """Resolve the active Custom Dynamic UPI QR provider adapter."""
    if _ACTIVE_PROVIDER_OVERRIDE is not None:
        return _ACTIVE_PROVIDER_OVERRIDE
    cfg = evaluate_custom_qr_configuration(settings)
    if cfg.mock_active:
        return DevTestMockCustomQRProvider(
            webhook_secret=settings.CUSTOM_QR_WEBHOOK_SECRET or "dev-test-custom-qr-webhook-secret",
            merchant_id=settings.CUSTOM_QR_MERCHANT_ID or "TEST_MERCHANT",
        )
    return UnconfiguredCustomQRProvider()

