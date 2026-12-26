"""Typed exception hierarchy for the Custom Dynamic UPI QR payment subsystem."""

from __future__ import annotations

from typing import Optional


class CustomQRError(Exception):
    """Base error for Custom Dynamic UPI QR operations."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "custom_qr_error",
        http_status: int = 500,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.http_status = http_status
        self.retryable = retryable


class CustomQRDisabledError(CustomQRError):
    def __init__(self, message: str = "Custom Dynamic UPI QR payment system is disabled pending activation.") -> None:
        super().__init__(message, code="custom_qr_disabled", http_status=503, retryable=False)


class CustomQRMissingCredentialsError(CustomQRError):
    def __init__(
        self,
        message: str = "Custom Dynamic UPI QR activation is pending: provider API credentials are not configured.",
        *,
        missing_fields: Optional[list[str]] = None,
    ) -> None:
        super().__init__(message, code="custom_qr_missing_credentials", http_status=503, retryable=False)
        self.missing_fields = missing_fields or []


class CustomQRProviderNotImplementedError(CustomQRError):
    def __init__(
        self,
        message: str = "Custom Dynamic UPI QR provider adapter awaits official provider API documentation.",
    ) -> None:
        super().__init__(message, code="custom_qr_awaiting_provider_docs", http_status=501, retryable=False)


class CustomQRAuthenticationError(CustomQRError):
    def __init__(self, message: str = "Failed to authenticate with the Custom Dynamic UPI QR provider.") -> None:
        super().__init__(message, code="custom_qr_auth_failed", http_status=502, retryable=False)


class CustomQRProviderTimeoutError(CustomQRError):
    def __init__(self, message: str = "Custom Dynamic UPI QR provider timed out.") -> None:
        super().__init__(message, code="custom_qr_timeout", http_status=504, retryable=True)


class CustomQRProviderUnavailableError(CustomQRError):
    def __init__(self, message: str = "Custom Dynamic UPI QR provider is temporarily unavailable.") -> None:
        super().__init__(message, code="custom_qr_provider_unavailable", http_status=503, retryable=True)


class CustomQRInvalidSignatureError(CustomQRError):
    def __init__(self, message: str = "Webhook signature verification failed.") -> None:
        super().__init__(message, code="custom_qr_invalid_signature", http_status=401, retryable=False)


class CustomQRReplayError(CustomQRError):
    def __init__(self, message: str = "Webhook replay protection check failed.") -> None:
        super().__init__(message, code="custom_qr_replay_rejected", http_status=401, retryable=False)


class CustomQRVerificationError(CustomQRError):
    def __init__(
        self,
        message: str,
        *,
        code: str = "custom_qr_verification_failed",
        discrepancy_type: Optional[str] = None,
    ) -> None:
        super().__init__(message, code=code, http_status=400, retryable=False)
        self.discrepancy_type = discrepancy_type


class CustomQRInvalidTransitionError(CustomQRError):
    def __init__(self, from_status: str, to_status: str) -> None:
        super().__init__(
            f"Invalid Custom QR payment status transition: {from_status} -> {to_status}",
            code="custom_qr_invalid_transition",
            http_status=409,
            retryable=False,
        )
        self.from_status = from_status
        self.to_status = to_status


class CustomQRDuplicateAttemptError(CustomQRError):
    def __init__(self, message: str = "An active dynamic QR payment attempt already exists for this order.") -> None:
        super().__init__(message, code="custom_qr_duplicate_attempt", http_status=409, retryable=False)


class CustomQRRefundUnavailableError(CustomQRError):
    def __init__(
        self,
        message: str = "Refunds are unavailable until the configured Custom Dynamic UPI QR provider supports and enables them.",
    ) -> None:
        super().__init__(message, code="custom_qr_refund_unavailable", http_status=501, retryable=False)

