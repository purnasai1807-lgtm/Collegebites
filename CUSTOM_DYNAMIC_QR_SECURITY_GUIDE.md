# Custom Dynamic UPI QR — Security Guide

## Core Security Guarantees
- **Server-side pricing only**: checkout calculates totals strictly from database prices; client-supplied totals are ignored.
- **No frontend secrets**: all API keys, secrets, and webhook signing keys stay strictly in backend env vars and are scrubbed from logs and audit records via `scrub_sensitive_data()`.
- **No mock payments in production**: `is_mock_provider_permitted()` unconditionally returns `False` in `production` and `staging`.
- **No fake QRs**: unconfigured servers fail closed (`503`) and show an "Activation Pending" notice.
- **HTTPS enforcement**: `CustomQRHttpClient` refuses non-HTTPS base URLs (`follow_redirects=False`, bounded timeout).
- **Cryptographic webhook verification**: raw-body signature verification runs before any payment confirmation; failures raise a security alert and log `REJECTED_SIGNATURE`.
- **Strict verification invariants**: merchant reference, exact amount (`Decimal`), currency, merchant ID, and provider transaction reference must all match before order confirmation.
- **Replay & duplicate protection**: timestamp window check + `UNIQUE(provider_name, event_id)` + `UNIQUE(provider_transaction_reference)`.
- **RBAC isolation**:
  - Students/guests access only their own order payment (scoped JWT or guest token).
  - Staff lookup (`/staff/payments`) is strictly read-only — staff cannot mark unverified payments paid.
  - Provider config, webhooks, batch reconciliation, refunds, and audit logs require `super_admin` / `college_admin`.
- **Sensitive data policy**: CampusBite AI never collects or stores UPI PINs, banking passwords, or payment OTPs.

