# CampusBite AI / CollegeBites — Payment Security

## 1. Non-Negotiable Preservation Rules

- **Existing Razorpay integration is preserved untouched** in `backend/app/integrations/razorpay_client.py`, `backend/app/api/payments/routes.py`, and `backend/app/services/payment_service.py`.
- **Custom Dynamic UPI QR payment module** (`backend/app/payments/custom_qr/`) is completely isolated with its own database tables, routes (`/api/v1/payments/custom-qr/*`), webhook endpoint (`/api/webhooks/custom-qr`), and configuration (`CUSTOM_QR_ENABLED=false` fail-closed by default until provider API docs & credentials are supplied).

## 2. Server-Side Payment Integrity Controls

1. **Zero Frontend Trust**: Orders always start with payment status `PENDING`. Frontend success messages never confirm an order, mark a payment `PAID`, or issue a pickup token.
2. **Backend Price Calculation**: Cart totals, taxes, and item prices are computed exclusively from database menu records during checkout.
3. **Razorpay Signature Verification**:
   - `POST /api/v1/payments/razorpay/verify` verifies the cryptographic HMAC signature using server-side `RAZORPAY_KEY_SECRET` before marking an order paid.
   - `POST /api/v1/payments/razorpay/webhook` verifies `X-Razorpay-Signature` against the raw request body using `RAZORPAY_WEBHOOK_SECRET`.
   - `GET /api/v1/payments/razorpay/config` exposes only the non-sensitive public `key_id` and feature flags—never secrets.
4. **Custom Dynamic QR Guardrails**:
   - Disabled (`503`) when `CUSTOM_QR_ENABLED=false` or credentials are missing; mock provider is strictly blocked in production.
   - Validates exact amount, currency (`INR`), merchant reference, order ID, and webhook authenticity before confirming an order.
   - Quarantines amount/currency mismatches and late payments as `REVIEW_REQUIRED` rather than auto-confirming.
   - HTTP client enforces `follow_redirects=False` and timeouts.
5. **Idempotency & Replay Prevention**:
   - Duplicate checkout calls honor `idempotency_key`.
   - Duplicate Razorpay or Custom QR webhooks cannot double-credit orders or generate duplicate pickup tokens (`CB-YYYYMMDD-NNN`).
   - Failed, cancelled, pending, or unverified payments never receive pickup tokens or confirmed-order receipts.
6. **Role-Based Payment Operations**:
   - Students cannot call `/api/v1/payments/counter/collect`, reconciliation, or refund endpoints (HTTP `403`).
   - Counter collection requires staff roles (`cashier`, `canteen_manager`, `college_admin`, `super_admin`) and enforces canteen scope.
   - No API permits arbitrary manual payment-status mutation to `PAID` without server verification.

## 3. Audit Trails & Secret Handling

- Sensitive payment fields (`razorpay_signature`, `webhook_secret`, `api_secret`, `client_secret`, `signing_key`, `upi_pin`, `otp`, `X-Custom-QR-Signature`) are scrubbed by `scrub_sensitive_data()` and `redact_secrets_in_text()` before logging or audit persistence.
- `SecurityMonitorPanel` surfaces `payment_errors_24h` and `webhook_failures_24h` alerts for admins.
- Production startup (`Settings.validate_production_secrets()`) fails closed if `RAZORPAY_TEST_MODE=true`, `RAZORPAY_KEY_ID` does not start with `rzp_live_`, or `RAZORPAY_KEY_SECRET` / `RAZORPAY_WEBHOOK_SECRET` are missing.

## 4. Operational Recommendations (External Config)

- Rotate `RAZORPAY_KEY_SECRET` and `RAZORPAY_WEBHOOK_SECRET` immediately if they were ever shared in chat, screenshots, or unencrypted channels.
- Configure Razorpay Dashboard webhook URL alerts to detect repeated delivery failures.
- Do not enable `CUSTOM_QR_ENABLED=true` until official provider documentation, sandbox verification tests, and webhook HMAC verification are completed.
