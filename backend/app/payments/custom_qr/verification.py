"""Strict server-side verification checks for Custom Dynamic UPI QR payments."""

from __future__ import annotations

from decimal import Decimal
from typing import Optional

from app.core.config import settings
from app.models.custom_qr import CustomQRPayment
from app.models.order import Order
from app.payments.custom_qr.errors import CustomQRVerificationError
from app.payments.custom_qr.types import CustomQRPaymentStatus


def _q2(val: Decimal) -> Decimal:
    return Decimal(str(val)).quantize(Decimal("0.01"))


def verify_payment_claims(
    *,
    payment: CustomQRPayment,
    order: Order,
    reported_merchant_reference: Optional[str],
    reported_amount: Optional[Decimal],
    reported_currency: Optional[str],
    reported_merchant_id: Optional[str],
    reported_status: CustomQRPaymentStatus,
    reported_provider_tx_ref: Optional[str],
) -> None:
    """Validate every critical payment invariant before confirming an order.

    Raises CustomQRVerificationError with discrepancy_type if any check fails.
    """
    if reported_merchant_reference and reported_merchant_reference.strip() != payment.merchant_reference:
        raise CustomQRVerificationError(
            f"Merchant reference mismatch: expected {payment.merchant_reference}, got {reported_merchant_reference}",
            code="merchant_reference_mismatch",
            discrepancy_type="merchant_ref_mismatch",
        )

    if reported_amount is None:
        raise CustomQRVerificationError(
            "Provider response did not include a verified amount.",
            code="missing_amount",
            discrepancy_type="amount_mismatch",
        )

    expected_amt = _q2(payment.amount)
    order_amt = _q2(order.total_amount)
    actual_amt = _q2(reported_amount)
    if expected_amt != order_amt or actual_amt != expected_amt:
        raise CustomQRVerificationError(
            f"Amount mismatch: expected ₹{expected_amt:.2f} {payment.currency}, provider reported ₹{actual_amt:.2f}",
            code="amount_mismatch",
            discrepancy_type="amount_mismatch",
        )

    expected_curr = (payment.currency or settings.CUSTOM_QR_CURRENCY or "INR").upper()
    if not reported_currency or reported_currency.strip().upper() != expected_curr:
        raise CustomQRVerificationError(
            f"Currency mismatch: expected {expected_curr}, provider reported {reported_currency!r}",
            code="currency_mismatch",
            discrepancy_type="currency_mismatch",
        )

    expected_mid = (payment.merchant_id or settings.CUSTOM_QR_MERCHANT_ID or "").strip()
    if expected_mid and reported_merchant_id and reported_merchant_id.strip() != expected_mid:
        raise CustomQRVerificationError(
            "Merchant account mismatch between configured account and provider callback.",
            code="merchant_account_mismatch",
            discrepancy_type="merchant_mismatch",
        )

    if reported_status == CustomQRPaymentStatus.SUCCESS and not (reported_provider_tx_ref or "").strip():
        raise CustomQRVerificationError(
            "Provider reported SUCCESS without a valid provider transaction reference.",
            code="missing_transaction_reference",
            discrepancy_type="missing_tx_ref",
        )

