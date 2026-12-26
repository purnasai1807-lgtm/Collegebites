"""Secure configuration loader and secret-free diagnostics for Custom Dynamic UPI QR."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

from app.core.config import Settings, settings


@dataclass(frozen=True)
class CustomQRConfigStatus:
    enabled: bool
    environment: str
    provider_name: str
    activation_state: str  # disabled | awaiting_credentials | awaiting_provider_docs | mock_dev_only | ready
    credentials_configured: bool
    webhook_secret_configured: bool
    merchant_id_configured: bool
    endpoints_configured: bool
    https_enforced: bool
    mock_active: bool
    supports_refunds: bool
    supports_single_use: bool
    currency: str
    country: str
    qr_expiry_minutes: int
    webhook_url: str
    missing_fields: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        """Return strictly non-secret configuration diagnostics for Admin/API responses."""
        return {
            "enabled": self.enabled,
            "environment": self.environment,
            "provider_name": self.provider_name,
            "activation_state": self.activation_state,
            "credentials_configured": self.credentials_configured,
            "webhook_secret_configured": self.webhook_secret_configured,
            "merchant_id_configured": self.merchant_id_configured,
            "endpoints_configured": self.endpoints_configured,
            "https_enforced": self.https_enforced,
            "mock_active": self.mock_active,
            "supports_refunds": self.supports_refunds,
            "supports_single_use": self.supports_single_use,
            "currency": self.currency,
            "country": self.country,
            "qr_expiry_minutes": self.qr_expiry_minutes,
            "webhook_url": self.webhook_url,
            "missing_fields": list(self.missing_fields),
            "warnings": list(self.warnings),
            "can_generate_qr": self.activation_state in ("ready", "mock_dev_only"),
        }


def _is_valid_https_url(url: str) -> bool:
    clean = (url or "").strip()
    if not clean:
        return False
    parsed = urlparse(clean)
    return parsed.scheme == "https" and bool(parsed.netloc)


def is_mock_provider_permitted(cfg: Settings = settings) -> bool:
    """Strictly forbid mock payment success in production under all circumstances."""
    if cfg.is_production or (cfg.ENVIRONMENT or "").strip().lower() in ("production", "prod", "staging"):
        return False
    return bool(cfg.CUSTOM_QR_ALLOW_MOCK) and (cfg.ENVIRONMENT or "").strip().lower() in (
        "development",
        "dev",
        "test",
        "local",
    )


def evaluate_custom_qr_configuration(cfg: Settings = settings) -> CustomQRConfigStatus:
    """Validate Custom Dynamic UPI QR environment settings without ever throwing or exposing secrets."""
    enabled = bool(cfg.CUSTOM_QR_ENABLED)
    env_mode = (cfg.CUSTOM_QR_ENVIRONMENT or "sandbox").strip().lower()
    if env_mode not in ("sandbox", "live"):
        env_mode = "sandbox"
    provider_name = (cfg.CUSTOM_QR_PROVIDER_NAME or "unconfigured").strip().lower()
    currency = (cfg.CUSTOM_QR_CURRENCY or "INR").strip().upper()
    country = (cfg.CUSTOM_QR_COUNTRY or "IN").strip().upper()
    expiry_mins = max(1, min(60, int(cfg.CUSTOM_QR_QR_EXPIRY_MINUTES or 10)))
    webhook_url = (cfg.CUSTOM_QR_WEBHOOK_URL or "").strip() or f"{cfg.public_frontend_url}/api/webhooks/custom-qr"

    warnings: list[str] = []
    missing: list[str] = []

    merchant_ok = bool((cfg.CUSTOM_QR_MERCHANT_ID or "").strip())
    auth_material_ok = bool(
        ((cfg.CUSTOM_QR_CLIENT_ID or "").strip() and (cfg.CUSTOM_QR_CLIENT_SECRET or "").strip())
        or ((cfg.CUSTOM_QR_API_KEY or "").strip() and (cfg.CUSTOM_QR_API_SECRET or "").strip())
        or (cfg.CUSTOM_QR_API_KEY or "").strip()
    )
    webhook_secret_ok = bool((cfg.CUSTOM_QR_WEBHOOK_SECRET or "").strip() or (cfg.CUSTOM_QR_SIGNING_KEY or "").strip())
    base_url = (cfg.CUSTOM_QR_API_BASE_URL or "").strip()
    endpoints_ok = bool(
        base_url
        and (cfg.CUSTOM_QR_CREATE_ENDPOINT or "").strip()
        and (cfg.CUSTOM_QR_STATUS_ENDPOINT or "").strip()
    )
    https_ok = _is_valid_https_url(base_url) if base_url else False

    if not merchant_ok:
        missing.append("CUSTOM_QR_MERCHANT_ID")
    if not auth_material_ok:
        missing.append("CUSTOM_QR_CLIENT_ID/CUSTOM_QR_CLIENT_SECRET or CUSTOM_QR_API_KEY/CUSTOM_QR_API_SECRET")
    if not webhook_secret_ok:
        missing.append("CUSTOM_QR_WEBHOOK_SECRET")
    if not base_url:
        missing.append("CUSTOM_QR_API_BASE_URL")
    if not (cfg.CUSTOM_QR_CREATE_ENDPOINT or "").strip():
        missing.append("CUSTOM_QR_CREATE_ENDPOINT")
    if not (cfg.CUSTOM_QR_STATUS_ENDPOINT or "").strip():
        missing.append("CUSTOM_QR_STATUS_ENDPOINT")

    if base_url and not https_ok:
        warnings.append("CUSTOM_QR_API_BASE_URL must use HTTPS in sandbox and live deployments.")
    if cfg.CUSTOM_QR_ALLOW_MOCK and not is_mock_provider_permitted(cfg):
        warnings.append("CUSTOM_QR_ALLOW_MOCK is ignored in production/staging environments.")
    if env_mode == "live" and cfg.is_production and not webhook_secret_ok:
        warnings.append("Webhook signature verification secret is required before enabling live mode.")

    mock_active = enabled and is_mock_provider_permitted(cfg) and provider_name in ("mock", "dev_mock")
    creds_configured = merchant_ok and auth_material_ok

    if not enabled:
        activation_state = "disabled"
    elif mock_active:
        activation_state = "mock_dev_only"
    elif not creds_configured or not webhook_secret_ok or not endpoints_ok:
        activation_state = "awaiting_credentials"
    elif provider_name in ("", "unconfigured", "placeholder"):
        activation_state = "awaiting_provider_docs"
    else:
        activation_state = "awaiting_provider_docs"

    return CustomQRConfigStatus(
        enabled=enabled,
        environment=env_mode,
        provider_name=provider_name,
        activation_state=activation_state,
        credentials_configured=creds_configured,
        webhook_secret_configured=webhook_secret_ok,
        merchant_id_configured=merchant_ok,
        endpoints_configured=endpoints_ok,
        https_enforced=https_ok if base_url else True,
        mock_active=mock_active,
        supports_refunds=bool(cfg.CUSTOM_QR_SUPPORTS_REFUNDS),
        supports_single_use=bool(cfg.CUSTOM_QR_SUPPORTS_SINGLE_USE),
        currency=currency,
        country=country,
        qr_expiry_minutes=expiry_mins,
        webhook_url=webhook_url,
        missing_fields=missing,
        warnings=warnings,
    )

