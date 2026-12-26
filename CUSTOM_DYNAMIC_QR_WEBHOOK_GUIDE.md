# Custom Dynamic UPI QR — Webhook Guide

## Dedicated Webhook Endpoint
```text
POST /api/webhooks/custom-qr
```
This endpoint is completely separate from the existing Razorpay webhook (`/api/v1/payments/razorpay/webhook`).

## Registering the Webhook
1. In your provider's merchant dashboard, register:
   `https://<your-production-domain>/api/webhooks/custom-qr`
2. Enable payment lifecycle events (success, failed, expired, processing, refund updates if supported).
3. Copy the provider's webhook signing secret into `CUSTOM_QR_WEBHOOK_SECRET`.

## Security & Processing Pipeline
Implemented in `backend/app/payments/custom_qr/webhook.py`:
1. Reads **raw request body bytes** before JSON parsing.
2. Calls `provider.verify_webhook(envelope)` — unverified signatures return `401`, are logged in `custom_qr_webhook_events` as `REJECTED_SIGNATURE`, and raise a security alert.
3. Calls `provider.process_webhook(envelope)` to normalize the event.
4. Enforces **replay window protection** (default 10 minutes if provider sends event timestamp).
5. Enforces **idempotency** via `UNIQUE(provider_name, event_id)` — duplicate callbacks return `{"status": "duplicate"}` without issuing duplicate tokens.
6. Verifies **merchant reference, exact amount, currency, merchant ID, and provider transaction reference**.
7. Any discrepancy or late payment on a cancelled order is quarantined in `REVIEW_REQUIRED` inside `custom_qr_reconciliations` (never silently discarded).
8. Only strictly verified `SUCCESS` events confirm the order, deduct inventory, and generate a single daily IST pickup token (`CB-YYYYMMDD-NNN`).

