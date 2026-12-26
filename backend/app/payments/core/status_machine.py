"""Strict state machine for the 10 Custom Dynamic UPI QR payment lifecycle states."""

from __future__ import annotations

from app.payments.custom_qr.errors import CustomQRInvalidTransitionError
from app.payments.custom_qr.types import CustomQRPaymentStatus

ALL_PAYMENT_STATUSES = frozenset(s.value for s in CustomQRPaymentStatus)

ALLOWED_CUSTOM_QR_TRANSITIONS: dict[str, frozenset[str]] = {
    "CREATED": frozenset({"PENDING", "PROCESSING", "FAILED", "EXPIRED", "CANCELLED", "REVIEW_REQUIRED"}),
    "PENDING": frozenset({"PENDING", "PROCESSING", "SUCCESS", "FAILED", "EXPIRED", "CANCELLED", "REVIEW_REQUIRED"}),
    "PROCESSING": frozenset({"PROCESSING", "SUCCESS", "FAILED", "EXPIRED", "REVIEW_REQUIRED"}),
    "SUCCESS": frozenset({"SUCCESS", "REFUND_PENDING", "REFUNDED", "REVIEW_REQUIRED"}),
    "FAILED": frozenset({"FAILED", "PENDING", "PROCESSING", "SUCCESS", "CANCELLED", "REVIEW_REQUIRED"}),
    "EXPIRED": frozenset({"EXPIRED", "PENDING", "SUCCESS", "CANCELLED", "REVIEW_REQUIRED"}),
    "CANCELLED": frozenset({"CANCELLED", "REVIEW_REQUIRED", "SUCCESS"}),
    "REFUND_PENDING": frozenset({"REFUND_PENDING", "REFUNDED", "FAILED", "REVIEW_REQUIRED"}),
    "REFUNDED": frozenset({"REFUNDED", "REVIEW_REQUIRED"}),
    "REVIEW_REQUIRED": frozenset({"REVIEW_REQUIRED", "SUCCESS", "FAILED", "REFUND_PENDING", "REFUNDED", "CANCELLED"}),
}

TERMINAL_OR_PAID_STATUSES = frozenset({"SUCCESS", "REFUND_PENDING", "REFUNDED"})
ACTIVE_OPEN_STATUSES = frozenset({"CREATED", "PENDING", "PROCESSING"})


def can_transition(from_status: str, to_status: str) -> bool:
    src = (from_status or "").upper()
    dst = (to_status or "").upper()
    return dst in ALLOWED_CUSTOM_QR_TRANSITIONS.get(src, frozenset())


def assert_valid_transition(from_status: str, to_status: str) -> str:
    src = (from_status or "").upper()
    dst = (to_status or "").upper()
    if dst not in ALL_PAYMENT_STATUSES:
        raise CustomQRInvalidTransitionError(src, dst)
    if not can_transition(src, dst):
        raise CustomQRInvalidTransitionError(src, dst)
    return dst

