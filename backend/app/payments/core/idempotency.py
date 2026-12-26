"""Scoped idempotency & merchant reference helpers for Custom Dynamic UPI QR."""

from __future__ import annotations

from uuid import UUID, uuid4


def generate_merchant_reference(order_number: str) -> str:
    """Create a globally unique merchant payment reference tied to the order number."""
    clean = "".join(ch for ch in (order_number or "ORD") if ch.isalnum() or ch in ("-", "_"))[:40]
    return f"CQR-{clean}-{uuid4().hex[:8].upper()}"


def generate_attempt_reference(merchant_reference: str, attempt_number: int) -> str:
    return f"{merchant_reference}-A{attempt_number:02d}-{uuid4().hex[:6].upper()}"


def generate_refund_reference(order_number: str) -> str:
    clean = "".join(ch for ch in (order_number or "ORD") if ch.isalnum() or ch in ("-", "_"))[:40]
    return f"CQREF-{clean}-{uuid4().hex[:8].upper()}"


def build_checkout_idempotency_key(raw_key: str | None, user_id: UUID | None) -> str | None:
    if not raw_key or not raw_key.strip():
        return None
    scope = str(user_id) if user_id else "guest"
    return f"cqr:{scope}:{raw_key.strip()}"[:140]

