"""Hardened HTTP client shell for future Custom Dynamic UPI QR provider adapters.

Does NOT invent any provider URLs, authentication headers, or request schemas.
Concrete provider adapters supply explicit paths, headers, and payload serialization
once official provider API documentation is received.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from app.core.logging import scrub_sensitive_data
from app.payments.custom_qr.errors import (
    CustomQRAuthenticationError,
    CustomQRMissingCredentialsError,
    CustomQRProviderTimeoutError,
    CustomQRProviderUnavailableError,
)

logger = logging.getLogger("collegebites.custom_qr.client")


class CustomQRHttpClient:
    """TLS-enforced, timeout-bounded HTTP transport shell with secret-scrubbed logging."""

    def __init__(
        self,
        *,
        base_url: str,
        timeout_seconds: float = 15.0,
        require_https: bool = True,
    ) -> None:
        clean_base = (base_url or "").strip().rstrip("/")
        if not clean_base:
            raise CustomQRMissingCredentialsError(
                "CUSTOM_QR_API_BASE_URL is not configured.",
                missing_fields=["CUSTOM_QR_API_BASE_URL"],
            )
        if require_https and not clean_base.startswith("https://"):
            raise CustomQRMissingCredentialsError(
                "CUSTOM_QR_API_BASE_URL must use HTTPS.",
                missing_fields=["CUSTOM_QR_API_BASE_URL"],
            )
        self.base_url = clean_base
        self.timeout_seconds = max(2.0, min(60.0, float(timeout_seconds)))

    def request_json(
        self,
        method: str,
        endpoint_path: str,
        *,
        headers: Optional[dict[str, str]] = None,
        json_body: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Execute an outbound HTTPS JSON request with strict error mapping and no secret leakage."""
        clean_path = (endpoint_path or "").strip()
        if not clean_path:
            raise CustomQRMissingCredentialsError("Provider endpoint path is not configured.")
        url = clean_path if clean_path.startswith("https://") else f"{self.base_url}/{clean_path.lstrip('/')}"
        req_headers = {"Accept": "application/json", **(headers or {})}

        try:
            with httpx.Client(timeout=self.timeout_seconds, follow_redirects=False) as client:
                resp = client.request(method.upper(), url, headers=req_headers, json=json_body, params=params)
        except httpx.TimeoutException as exc:
            logger.warning("Custom QR provider request timed out: %s %s", method, clean_path)
            raise CustomQRProviderTimeoutError() from exc
        except httpx.RequestError as exc:
            logger.warning("Custom QR provider network error: %s %s (%s)", method, clean_path, type(exc).__name__)
            raise CustomQRProviderUnavailableError() from exc

        if resp.status_code in (401, 403):
            logger.warning("Custom QR provider authentication failed: HTTP %s", resp.status_code)
            raise CustomQRAuthenticationError(f"Provider rejected credentials (HTTP {resp.status_code}).")
        if resp.status_code >= 500:
            logger.warning("Custom QR provider server error: HTTP %s", resp.status_code)
            raise CustomQRProviderUnavailableError(f"Provider unavailable (HTTP {resp.status_code}).")
        if resp.status_code >= 400:
            logger.warning("Custom QR provider client error: HTTP %s", resp.status_code)
            raise CustomQRProviderUnavailableError(f"Provider rejected request (HTTP {resp.status_code}).")

        try:
            data = resp.json()
        except ValueError as exc:
            raise CustomQRProviderUnavailableError("Provider returned non-JSON response.") from exc

        if not isinstance(data, dict):
            return {"data": scrub_sensitive_data(data)}
        return data

    def sanitize_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        return scrub_sensitive_data(payload)

