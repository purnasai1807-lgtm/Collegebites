# Custom Dynamic UPI QR — API Configuration Guide

All credentials live strictly server-side in environment variables (never in frontend code, Vite `VITE_*` variables, or Git).

## Environment Variables (`backend/.env.example`)
| Variable | Purpose | Mandatory When Live |
| --- | --- | --- |
| `CUSTOM_QR_ENABLED` | Master feature flag (`false` until ready) | Yes (`true`) |
| `CUSTOM_QR_ENVIRONMENT` | `sandbox` or `live` | Yes |
| `CUSTOM_QR_PROVIDER_NAME` | Registered adapter identifier | Yes |
| `CUSTOM_QR_MERCHANT_ID` | Provider merchant ID | Yes |
| `CUSTOM_QR_CLIENT_ID` / `CUSTOM_QR_CLIENT_SECRET` | OAuth/client credentials (if required by provider) | Provider-dependent |
| `CUSTOM_QR_API_KEY` / `CUSTOM_QR_API_SECRET` | API key/secret pair (if required by provider) | Provider-dependent |
| `CUSTOM_QR_WEBHOOK_SECRET` | Shared secret for webhook signature verification | Yes |
| `CUSTOM_QR_SIGNING_KEY` | Request/payload signing key (if required by provider) | Provider-dependent |
| `CUSTOM_QR_API_BASE_URL` | Provider HTTPS API base URL (HTTPS required) | Yes |
| `CUSTOM_QR_CREATE_ENDPOINT` | Dynamic QR / payment creation endpoint path | Yes |
| `CUSTOM_QR_STATUS_ENDPOINT` | Payment status / verification endpoint path | Yes |
| `CUSTOM_QR_REFUND_ENDPOINT` | Refund endpoint path (only if supported) | Optional |
| `CUSTOM_QR_WEBHOOK_URL` | Public webhook callback URL | Yes |
| `CUSTOM_QR_CURRENCY` | Default `INR` | Yes |
| `CUSTOM_QR_COUNTRY` | Default `IN` | Yes |
| `CUSTOM_QR_QR_EXPIRY_MINUTES` | Dynamic QR validity window (default `10`) | Optional |
| `CUSTOM_QR_HTTP_TIMEOUT_SECONDS` | Outbound API timeout (default `15`) | Optional |
| `CUSTOM_QR_SUPPORTS_REFUNDS` | Set `true` only if provider supports & enables refunds | Optional |
| `CUSTOM_QR_SUPPORTS_SINGLE_USE` | Single-use dynamic QR flag (default `true`) | Optional |

## Where to Enter Credentials
- **Vercel**: Project Settings → Environment Variables (`Production` / `Preview`).
- **Local dev**: Copy `backend/.env.example` → `backend/.env` (never commit `.env`).
- **Never** expose `CUSTOM_QR_*` secrets in frontend builds or `Admin Console` responses.

## Secret-Free Diagnostics
Open **Admin Console → Custom UPI QR → Provider Config** (or call `GET /api/v1/payments/custom-qr/admin/config`) to inspect readiness flags, missing variable names, HTTPS enforcement, and webhook URL without exposing secret values.

> Note: After reviewing the selected provider's official documentation, remove any variables that provider does not require.

