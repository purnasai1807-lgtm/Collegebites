import hashlib
import hmac
import secrets
from decimal import Decimal
from typing import Any, Optional

import razorpay
import requests
from fastapi import HTTPException

from app.core.config import settings

_LOCAL_TEST_KEY_ID = "rzp_test_collegebites_local"
_LOCAL_TEST_KEY_SECRET = "rzp_test_secret_collegebites_local"
_LOCAL_TEST_WEBHOOK_SECRET = "rzp_webhook_secret_collegebites_local"


class RazorpayGateway:
    """
    Razorpay Standard Checkout integration powered by the official `razorpay` Python SDK.
    Razorpay is the sole online payment gateway supported by CollegeBites.
    Secrets (`RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`) never leave the backend.
    """

    def __init__(self) -> None:
        self._use_live_api_override: Optional[bool] = None
        self._key_id_override: Optional[str] = None
        self._key_secret_override: Optional[str] = None

    @property
    def is_configured(self) -> bool:
        return bool(settings.RAZORPAY_KEY_ID.strip() and settings.RAZORPAY_KEY_SECRET.strip())

    @property
    def use_live_api(self) -> bool:
        if self._use_live_api_override is not None:
            return self._use_live_api_override
        return self.is_configured

    @use_live_api.setter
    def use_live_api(self, value: Optional[bool]) -> None:
        self._use_live_api_override = value

    @property
    def public_key_id(self) -> Optional[str]:
        return settings.RAZORPAY_KEY_ID.strip() or None

    @property
    def key_id(self) -> str:
        if self._key_id_override is not None:
            return self._key_id_override
        configured = settings.RAZORPAY_KEY_ID.strip()
        if configured:
            return configured
        if settings.is_production:
            raise HTTPException(
                status_code=503,
                detail="Razorpay payment gateway (RAZORPAY_KEY_ID) is not configured in production.",
            )
        return _LOCAL_TEST_KEY_ID

    @key_id.setter
    def key_id(self, value: Optional[str]) -> None:
        self._key_id_override = value

    @property
    def key_secret(self) -> str:
        if self._key_secret_override is not None:
            return self._key_secret_override
        configured = settings.RAZORPAY_KEY_SECRET.strip()
        if configured:
            return configured
        if settings.is_production:
            raise HTTPException(
                status_code=503,
                detail="Razorpay payment gateway (RAZORPAY_KEY_SECRET) is not configured in production.",
            )
        return _LOCAL_TEST_KEY_SECRET

    @key_secret.setter
    def key_secret(self, value: Optional[str]) -> None:
        self._key_secret_override = value

    @property
    def webhook_secret(self) -> str:
        configured = settings.RAZORPAY_WEBHOOK_SECRET.strip()
        if configured:
            return configured
        if settings.is_production:
            return ""
        return _LOCAL_TEST_WEBHOOK_SECRET

    def _client(self) -> razorpay.Client:
        return razorpay.Client(auth=(self.key_id, self.key_secret))

    def create_order(
        self,
        *,
        amount_inr: Decimal,
        receipt_ref: str,
        notes: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        amount_paise = int((amount_inr * 100).quantize(Decimal("1")))
        if amount_paise < 100:
            raise HTTPException(
                status_code=400,
                detail="Minimum payment amount for Razorpay is ₹1.00 (100 paise).",
            )
        if self.use_live_api:
            payload = {
                "amount": amount_paise,
                "currency": "INR",
                "receipt": receipt_ref[:40],
                "payment_capture": 1,
                "notes": notes or {},
            }
            try:
                return self._client().order.create(data=payload)
            except razorpay.errors.BadRequestError as exc:
                msg = str(exc) or "Razorpay request error"
                if "auth" in msg.lower():
                    raise HTTPException(
                        status_code=401,
                        detail="Razorpay authentication failed. Verify server RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET.",
                    ) from exc
                raise HTTPException(status_code=502, detail=f"Razorpay order creation error: {msg}") from exc
            except (
                razorpay.errors.GatewayError,
                razorpay.errors.ServerError,
                requests.exceptions.RequestException,
            ) as exc:
                raise HTTPException(
                    status_code=502,
                    detail="Razorpay gateway temporarily unreachable while creating order.",
                ) from exc

        if settings.is_production:
            raise HTTPException(
                status_code=503,
                detail="Razorpay payment gateway credentials (RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET) are not configured in production.",
            )
        return {
            "id": f"order_test_{secrets.token_hex(8)}",
            "entity": "order",
            "amount": amount_paise,
            "currency": "INR",
            "receipt": receipt_ref[:40],
            "status": "created",
        }

    def verify_payment_signature(
        self,
        *,
        razorpay_order_id: str,
        razorpay_payment_id: str,
        razorpay_signature: str,
    ) -> bool:
        if not (razorpay_order_id and razorpay_payment_id and razorpay_signature):
            return False
        if self.use_live_api:
            try:
                self._client().utility.verify_payment_signature(
                    {
                        "razorpay_order_id": razorpay_order_id.strip(),
                        "razorpay_payment_id": razorpay_payment_id.strip(),
                        "razorpay_signature": razorpay_signature.strip(),
                    }
                )
                return True
            except razorpay.errors.SignatureVerificationError:
                return False
        if settings.is_production and not self.is_configured:
            return False
        secret = self.key_secret
        msg = f"{razorpay_order_id.strip()}|{razorpay_payment_id.strip()}".encode("utf-8")
        expected = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, razorpay_signature.strip())

    def compute_test_payment_signature(self, *, razorpay_order_id: str, razorpay_payment_id: str) -> str:
        if settings.is_production:
            raise RuntimeError("Test signature helper is disabled in production.")
        secret = settings.RAZORPAY_KEY_SECRET.strip() or _LOCAL_TEST_KEY_SECRET
        body = f"{razorpay_order_id}|{razorpay_payment_id}".encode("utf-8")
        return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()

    def verify_webhook_signature(self, *, raw_body: bytes, x_razorpay_signature: str) -> bool:
        if not raw_body or not x_razorpay_signature:
            return False
        secret = self.webhook_secret
        if not secret:
            return False
        expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, x_razorpay_signature.strip())

    def compute_test_webhook_signature(self, *, raw_body: bytes) -> str:
        if settings.is_production:
            raise RuntimeError("Test webhook signature helper is disabled in production.")
        secret = settings.RAZORPAY_WEBHOOK_SECRET.strip() or _LOCAL_TEST_WEBHOOK_SECRET
        return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()

    def fetch_payment(self, razorpay_payment_id: str) -> Optional[dict[str, Any]]:
        if not self.use_live_api or not razorpay_payment_id:
            return None
        try:
            return self._client().payment.fetch(razorpay_payment_id.strip())
        except (
            razorpay.errors.BadRequestError,
            razorpay.errors.GatewayError,
            razorpay.errors.ServerError,
            requests.exceptions.RequestException,
        ):
            return None

    def capture_payment(self, razorpay_payment_id: str, amount_paise: int, currency: str = "INR") -> Optional[dict[str, Any]]:
        if not self.use_live_api or not razorpay_payment_id:
            return None
        try:
            return self._client().payment.capture(razorpay_payment_id.strip(), amount_paise, {"currency": currency})
        except (
            razorpay.errors.BadRequestError,
            razorpay.errors.GatewayError,
            razorpay.errors.ServerError,
            requests.exceptions.RequestException,
        ):
            return None

    def fetch_order(self, razorpay_order_id: str) -> Optional[dict[str, Any]]:
        if not self.use_live_api or not razorpay_order_id:
            return None
        try:
            return self._client().order.fetch(razorpay_order_id.strip())
        except (
            razorpay.errors.BadRequestError,
            razorpay.errors.GatewayError,
            razorpay.errors.ServerError,
            requests.exceptions.RequestException,
        ):
            return None

    def fetch_order_payments(self, razorpay_order_id: str) -> list[dict[str, Any]]:
        if not self.use_live_api or not razorpay_order_id:
            return []
        try:
            resp = self._client().order.payments(razorpay_order_id.strip())
            if isinstance(resp, dict) and isinstance(resp.get("items"), list):
                return resp["items"]
            return []
        except (
            razorpay.errors.BadRequestError,
            razorpay.errors.GatewayError,
            razorpay.errors.ServerError,
            requests.exceptions.RequestException,
        ):
            return []

    def refund_payment(
        self,
        razorpay_payment_id: str,
        amount_paise: int,
        *,
        notes: Optional[dict[str, Any]] = None,
        speed: str = "normal",
    ) -> dict[str, Any]:
        """
        Issue a refund to the original payment method via Razorpay.
        Raises RuntimeError when live API is not configured or the gateway rejects the refund.
        """
        if not razorpay_payment_id or not razorpay_payment_id.strip():
            raise RuntimeError("Missing Razorpay payment ID for refund.")
        if int(amount_paise) <= 0:
            raise RuntimeError("Refund amount must be positive.")
        if not self.use_live_api:
            raise RuntimeError(
                "Razorpay live API credentials are not configured; cannot execute automated guest refund."
            )
        payload: dict[str, Any] = {
            "amount": int(amount_paise),
            "speed": speed if speed in ("normal", "optimum") else "normal",
        }
        if notes:
            payload["notes"] = {str(k): str(v)[:250] for k, v in notes.items()}
        try:
            return self._client().payment.refund(razorpay_payment_id.strip(), payload)
        except (
            razorpay.errors.BadRequestError,
            razorpay.errors.GatewayError,
            razorpay.errors.ServerError,
            requests.exceptions.RequestException,
        ) as exc:
            raise RuntimeError(f"Razorpay refund failed: {exc}") from exc

    def create_refund(
        self,
        *,
        provider_payment_id: str,
        amount: Decimal,
        idempotency_key: str,
        reason: str,
        notes: Optional[dict[str, str]] = None,
    ) -> dict[str, Any]:
        """Initiate a Razorpay refund with idempotent notes/receipt. Raises in production if unconfigured."""
        amount_paise = int((Decimal(str(amount)) * 100).quantize(Decimal("1")))
        if amount_paise <= 0:
            raise ValueError("Refund amount must be greater than zero.")
        clean_pid = (provider_payment_id or "").strip()
        if not clean_pid:
            raise ValueError("provider_payment_id is required to initiate a refund.")
        if self.use_live_api:
            merged_notes = {
                **(notes or {}),
                "reason": reason[:200],
                "idempotency_key": idempotency_key[:200],
            }
            resp = self.refund_payment(clean_pid, amount_paise, notes=merged_notes, speed="normal")
            raw_status = str((resp or {}).get("status") or "pending").lower()
            return {
                "provider_refund_id": (resp or {}).get("id"),
                "status": raw_status,
                "amount": float(Decimal(str((resp or {}).get("amount", amount_paise))) / Decimal("100")),
                "currency": (resp or {}).get("currency") or "INR",
                "raw": resp or {},
            }
        if settings.is_production:
            raise RuntimeError("Live Razorpay credentials are required to process refunds in production.")
        digest = hashlib.sha256(f"{clean_pid}|{idempotency_key}".encode("utf-8")).hexdigest()[:14]
        return {
            "provider_refund_id": f"rfnd_test_{digest}",
            "status": "processed",
            "amount": float(Decimal(str(amount)).quantize(Decimal("0.01"))),
            "currency": "INR",
            "mode": "test",
            "raw": {
                "id": f"rfnd_test_{digest}",
                "payment_id": clean_pid,
                "amount": amount_paise,
                "currency": "INR",
                "status": "processed",
                "receipt": idempotency_key[:40],
            },
        }

    def fetch_refund(self, provider_payment_id: str, provider_refund_id: str) -> dict[str, Any]:
        """Fetch the latest status of an existing Razorpay refund."""
        clean_pid = (provider_payment_id or "").strip()
        clean_rid = (provider_refund_id or "").strip()
        if not clean_rid:
            raise ValueError("provider_refund_id is required to fetch refund status.")
        if self.use_live_api:
            client = self._client()
            try:
                resp = client.payment.fetch_refund(clean_pid, clean_rid) if clean_pid else client.refund.fetch(clean_rid)
            except Exception:
                resp = client.refund.fetch(clean_rid)
            return {
                "provider_refund_id": (resp or {}).get("id") or clean_rid,
                "status": str((resp or {}).get("status") or "pending").lower(),
                "raw": resp or {},
            }
        if settings.is_production:
            raise RuntimeError("Live Razorpay credentials are required to fetch refunds in production.")
        return {
            "provider_refund_id": clean_rid,
            "status": "processed",
            "mode": "test",
            "raw": {"id": clean_rid, "status": "processed"},
        }

    def fetch_payment_refunds(self, provider_payment_id: str) -> list[dict[str, Any]]:
        """Fetch all refunds associated with a Razorpay payment ID."""
        clean_pid = (provider_payment_id or "").strip()
        if not clean_pid or not self.use_live_api:
            return []
        try:
            resp = self._client().payment.fetch_multiple_refund(clean_pid)
            items = (resp or {}).get("items") or []
            return items if isinstance(items, list) else []
        except (
            razorpay.errors.BadRequestError,
            razorpay.errors.GatewayError,
            razorpay.errors.ServerError,
            requests.exceptions.RequestException,
        ):
            return []


razorpay_gateway = RazorpayGateway()
