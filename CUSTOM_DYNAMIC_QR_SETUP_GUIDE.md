# Custom Dynamic UPI QR — Setup Guide

This guide describes how to activate the independent **Custom Dynamic UPI QR** payment subsystem in CampusBite AI / CollegeBites **without modifying or disturbing the existing Razorpay integration**.

## Current State
- Backend module (`backend/app/payments/`), 8 database tables (`b2e3f4a5c6d7`), API routes, dedicated webhook (`/api/webhooks/custom-qr`), Student Checkout UI, Staff Lookup UI, and Admin Console tab (`Custom UPI QR`) are all **implemented and tested**.
- Razorpay remains **100% untouched** and active as the default checkout flow.
- By default `CUSTOM_QR_ENABLED=false`, so missing credentials never break startup, checkout, or Razorpay.

## Activation Checklist
1. **Select a dynamic UPI QR provider** (bank/NPCI PSP/gateway) and obtain official API documentation.
2. **Implement the concrete adapter** subclassing `CustomQRProvider` in `backend/app/payments/custom_qr/provider.py` (implementing all 12 methods using the official docs — never invent endpoints or signature algorithms).
3. **Wire the adapter** inside `get_custom_qr_provider()` when `cfg.provider_name == "<your_provider>"`.
4. **Apply database migration** (`alembic upgrade head` → `b2e3f4a5c6d7`).
5. **Paste credentials** into your deployment environment variables (see `CUSTOM_DYNAMIC_QR_API_CONFIGURATION.md`).
6. **Register the webhook URL** `<PUBLIC_URL>/api/webhooks/custom-qr` in your provider dashboard (see `CUSTOM_DYNAMIC_QR_WEBHOOK_GUIDE.md`).
7. **Run sandbox verification** (see `CUSTOM_DYNAMIC_QR_TESTING_GUIDE.md`).
8. **Switch to live mode** once sandbox verification passes (`CUSTOM_QR_ENVIRONMENT=live`, `CUSTOM_QR_ENABLED=true`).

