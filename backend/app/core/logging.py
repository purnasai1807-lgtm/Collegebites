import json
import logging
import re
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

from app.core.config import settings

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")

_SENSITIVE_KEY_TOKENS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "signature",
    "private_key",
    "access_key",
    "refresh_token",
    "access_token",
    "database_url",
    "redis_url",
    "webhook_secret",
    "razorpay_key_secret",
    "client_secret",
    "api_secret",
    "signing_key",
    "custom_qr_secret",
    "x_custom_qr_signature",
    "upi_pin",
    "otp",
    "otp_code",
    "otp_secret",
    "brevo_api_key",
    "api-key",
    "mfa_secret",
    "mfa_pending_secret",
    "mfa_challenge_token",
    "recovery_code",
    "totp_code",
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9\-._~+/]+=*"), r"\1[REDACTED]"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED_JWT]"),
    (re.compile(r"\brzp_(?:live|test)_[A-Za-z0-9]{8,}\b"), "[REDACTED_RZP_KEY]"),
    (re.compile(r"\bxkeysib-[A-Za-z0-9\-_]{16,}\b"), "[REDACTED_BREVO_KEY]"),
    (re.compile(r"(?i)((?:postgres(?:ql)?|redis|rediss|amqp)://[^:\s/]+:)([^@\s]+)(@)"), r"\1[REDACTED]\3"),
    (
        re.compile(
            r"(?i)(\b(?:password|passwd|secret|api_key|webhook_secret|razorpay_signature|access_token|refresh_token)\b\s*[:=]\s*['\"]?)([^'\",\s&}]+)"
        ),
        r"\1[REDACTED]",
    ),
)


def redact_secrets_in_text(text_val: str) -> str:
    """Scrub credentials, JWTs, Razorpay keys, and DB passwords from log strings."""
    if not text_val:
        return text_val
    redacted = text_val
    for pattern, repl in _SECRET_PATTERNS:
        redacted = pattern.sub(repl, redacted)
    return redacted


def scrub_sensitive_data(obj: Any, *, depth: int = 0) -> Any:
    """Recursively redact sensitive keys and secret patterns before storing in AuditLog or Incidents."""
    if depth > 6:
        return obj
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in _SENSITIVE_KEY_TOKENS) and not kl.endswith("_count") and not kl.endswith("_id"):
                cleaned[k] = "[REDACTED]"
            else:
                cleaned[k] = scrub_sensitive_data(v, depth=depth + 1)
        return cleaned
    if isinstance(obj, list):
        return [scrub_sensitive_data(item, depth=depth + 1) for item in obj]
    if isinstance(obj, str):
        return redact_secrets_in_text(obj)
    return obj


class _RequestIdAndSecretFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = request_id_ctx.get()
        if isinstance(record.msg, str):
            try:
                formatted = record.getMessage()
                safe = redact_secrets_in_text(formatted)
                if safe != formatted:
                    record.msg = safe
                    record.args = ()
            except Exception:
                record.msg = redact_secrets_in_text(str(record.msg))
                record.args = ()
        return True


class _JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "request_id": getattr(record, "request_id", request_id_ctx.get()),
            "msg": redact_secrets_in_text(record.getMessage()),
        }
        if record.exc_info:
            payload["exc"] = redact_secrets_in_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str)


def setup_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(_RequestIdAndSecretFilter())
    if (settings.LOG_FORMAT or "").strip().lower() == "json":
        handler.setFormatter(_JsonLogFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s [%(name)s] [req=%(request_id)s] %(message)s")
        )
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)


logger = logging.getLogger("collegebites")
