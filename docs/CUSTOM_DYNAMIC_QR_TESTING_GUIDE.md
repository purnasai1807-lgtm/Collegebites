# Custom Dynamic UPI QR — Testing Guide

## Automated Test Suite
Location: `backend/tests/test_custom_qr_payments.py`

Run locally (SQLite):
```powershell
$env:TEST_DATABASE_URL = "sqlite:///./test_custom_qr.db"
Push-Location backend
py -m pytest tests/test_custom_qr_payments.py -v
Pop-Location
```

Covered scenarios:
- Missing credentials fail closed (`503`) with zero orders created and Razorpay intact
- Production/staging unconditionally block mock provider
- HTTP client `401` auth failure & timeout mapping
- Dynamic QR creation, server-side pricing, idempotent checkout replay
- Pending/failed/expired payments do NOT generate pickup tokens
- QR regeneration creates new attempt & deactivates previous attempt
- Invalid webhook signature rejected (`401`) and logged
- Duplicate webhook delivery strictly idempotent (single `CB-YYYYMMDD-NNN` token)
- Wrong amount, wrong currency, and late payment quarantined as `REVIEW_REQUIRED`
- Reconciliation recovers missing webhooks and logs discrepancy type
- Refund capability gate (blocked when unavailable; works end-to-end when supported)
- RBAC enforcement on staff & admin endpoints
- Concurrent checkouts generate unique references & unique daily pickup tokens

## Sandbox Verification Checklist (Once Credentials Arrive)
1. Generate a live sandbox dynamic QR for a small test item.
2. Verify QR displays exact server-computed amount and expiry countdown.
3. Complete payment in provider sandbox → verify webhook arrives at `/api/webhooks/custom-qr` with `signature_verified=true`.
4. Confirm order moves to `PLACED`, pickup token `CB-YYYYMMDD-NNN` is issued once, and inventory deducts once.
5. Replay the same webhook → verify `status: "duplicate"` and no second token.
6. Test expired QR regeneration and cancellation.
7. Run **Admin Console → Custom UPI QR → Reconciliation → Run Reconciliation**.

