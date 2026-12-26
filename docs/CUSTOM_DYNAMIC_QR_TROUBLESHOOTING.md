# Custom Dynamic UPI QR — Troubleshooting Guide

| Symptom | Likely Cause | Resolution |
| --- | --- | --- |
| Checkout shows **Activation Pending** (`503`) | `CUSTOM_QR_ENABLED=false`, missing env vars, or concrete provider adapter not yet wired | Check **Admin Console → Custom UPI QR → Provider Config** for `missing_fields` and complete adapter setup |
| `401 Invalid Webhook Signature` | Wrong `CUSTOM_QR_WEBHOOK_SECRET`, reverse proxy modifying raw body, or header name mismatch | Verify raw body passthrough, check header name expected by the concrete provider adapter, rotate/update secret |
| `401 Replay Rejected` | Provider server clock drift or delayed webhook past 10-minute window | Verify NTP clock sync and adjust `WEBHOOK_REPLAY_WINDOW_MINUTES` only if provider docs specify a longer retry window |
| Payment stuck in `PENDING` after student paid | Webhook delayed or blocked | Click **Check Payment Status** on order tracking, or run **Admin Console → Custom UPI QR → Reconciliation → Run Reconciliation** (logs `missing_webhook` if recovered) |
| Payment marked `REVIEW_REQUIRED` | Wrong amount, wrong currency, merchant mismatch, duplicate transaction ref, or late payment on cancelled order | Inspect `custom_qr_reconciliations` & `custom_qr_payment_audit_logs`; resolve via finance/admin review without deleting records |
| Refund returns `501` | Provider does not support refunds or `CUSTOM_QR_SUPPORTS_REFUNDS=false` | Confirm provider refund API support before enabling `CUSTOM_QR_SUPPORTS_REFUNDS=true` |
| `CUSTOM_QR_ALLOW_MOCK` ignored | App running in `production` or `staging` | Intentional security safeguard — real provider credentials are required outside dev/test |
| Razorpay stopped working? | Should never happen (completely isolated subsystem) | Verify `RAZORPAY_*` env vars remain untouched; Custom QR uses only `CUSTOM_QR_*` vars and `/api/webhooks/custom-qr` |

