# Custom Dynamic UPI QR — Deployment Guide

## Database Migration (Neon PostgreSQL)
Run **before or alongside** deploying the backend:
```bash
cd backend
alembic current
alembic upgrade head   # applies b2e3f4a5c6d7 on top of a1d2e3f4b5c6
```
Tables created (completely separate from Razorpay):
- `custom_qr_payments`
- `custom_qr_payment_attempts`
- `custom_qr_transactions`
- `custom_qr_webhook_events`
- `custom_qr_refunds`
- `custom_qr_settlements`
- `custom_qr_reconciliations`
- `custom_qr_payment_audit_logs`

## Safe Rollout Sequence
1. Deploy with `CUSTOM_QR_ENABLED=false` first — verifies migration & health without affecting Razorpay.
2. Add sandbox credentials (`CUSTOM_QR_ENVIRONMENT=sandbox`, `CUSTOM_QR_ENABLED=true`) and implement the concrete provider adapter.
3. Register sandbox webhook URL `/api/webhooks/custom-qr`.
4. Complete sandbox test cases (see `CUSTOM_DYNAMIC_QR_TESTING_GUIDE.md`).
5. Swap to live credentials and set `CUSTOM_QR_ENVIRONMENT=live`.
6. Monitor **Admin Console → Custom UPI QR** (Overview, Webhook Logs, Reconciliation, Audit Logs).

## Rollback
Set `CUSTOM_QR_ENABLED=false` to immediately fail closed for new custom QR checkouts while keeping Razorpay and all historical records completely intact.

