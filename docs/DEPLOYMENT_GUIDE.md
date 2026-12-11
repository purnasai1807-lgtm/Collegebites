# CollegeBites — Production Deployment & Operations Guide

## 1. Architecture Summary
CollegeBites runs as one unified campus cafeteria ecosystem across:
- **Customer Web, Staff & College Owner Portals (`frontend/`)**: React 18 + Vite + TypeScript + Tailwind CSS (PWA with `manifest.webmanifest` and `sw.js`).
- **Android & iOS Mobile App (`mobile/`)**: Expo Router + React Native + TypeScript connecting to the exact same FastAPI backend, database, and business rules.
- **Backend API, Realtime SSE/WS & Analytics (`backend/`)**: FastAPI + SQLAlchemy 2 + Alembic + Neon PostgreSQL + Redis + Celery (deployed natively on Vercel Services via `vercel.json`, or self-hosted via `docker-compose.prod.yml` / `render.yaml`).
- **Thermal Print Agent (`print-agent/`)**: Local ESC/POS daemon polling signed kitchen KOT and counter receipt print jobs.

## 2. Supported Hosting Targets
1. **Configured target: Vercel Services + Neon PostgreSQL + Upstash Redis** (see the repository's deployment configuration)
   - Configured URL: `https://collegebites-smart-campus.vercel.app/` (current availability and account access are not verified here).
   - Scheduled maintenance (`POST /api/v1/admin/maintenance/run`) must be configured in the hosting schedule and authenticated with `CRON_SECRET`.
2. **Self-Hosted Campus Server / VPS: Docker Compose** (`docker-compose.prod.yml`)
   - Includes PostgreSQL 16, Redis 7, multi-worker FastAPI backend, Celery worker, Celery Beat (daily closing at 22:30 IST + 15-min inventory alert scan), and Nginx SPA + WebSocket/SSE reverse proxy.
3. **Alternative PaaS: Render** (`render.yaml`)
   - Ready-to-deploy Blueprint for managed Python API + static web hosting.

## 3. Environment Variables & Credentials

Use `.env.staging.example` for staging and `.env.production.example` for production. Production startup fails closed unless signing secrets and a 32+ character `CRON_SECRET` are present, Razorpay uses a live key with its server and webhook secrets, and `RAZORPAY_TEST_MODE=false`.

### Core Required Secrets
- `ENVIRONMENT=production`
- `DATABASE_URL` (Neon pooled `-pooler` PostgreSQL connection string with `sslmode=require`)
- `DATABASE_URL_UNPOOLED` (Neon direct non-pooler URL — automatically preferred by `backend/migrations/env.py` for PgBouncer-safe Alembic DDL)
- `SECRET_KEY` (64+ random character JWT signing key)
- `QR_SIGNING_SECRET` (64+ random character HMAC-SHA256 key for pickup QRs, kitchen ready QRs & guest tokens)
- `CRON_SECRET` (32+ char secret authenticating `POST /api/v1/admin/maintenance/run`)
- `PUBLIC_BASE_URL=https://collegebites-smart-campus.vercel.app`
- `PUBLIC_FRONTEND_URL=https://collegebites-smart-campus.vercel.app`
- `CORS_ORIGINS=https://collegebites-smart-campus.vercel.app`
- `REDIS_URL` (Upstash/managed Redis URL for shared cache, rate-limiting & Celery)

### Razorpay Online Payment Gateway (Sole Gateway — Exact Menu Price, No Refunds)
- **Backend / Serverless ONLY (NEVER expose secrets to frontend or mobile):**
  - `RAZORPAY_KEY_ID` (`rzp_live_...` in production, `rzp_test_...` in staging)
  - `RAZORPAY_KEY_SECRET` (server-side HMAC signature & capture verification secret)
  - `RAZORPAY_WEBHOOK_SECRET` (required to activate signed Razorpay webhooks)
  - `RAZORPAY_TEST_MODE=false` in production
- **Razorpay Dashboard Webhook Setup:**
  - Endpoint: `POST https://collegebites-smart-campus.vercel.app/api/v1/payments/razorpay/webhook`
  - Events: `payment.captured`, `order.paid`, `payment.failed`
  - Secret: matches `RAZORPAY_WEBHOOK_SECRET`

### Optional Activation Credentials (Gracefully Degraded When Absent)
- **Encrypted Backups**: `BACKUP_ENCRYPTION_KEY` (dedicated Fernet/hex key; falls back to derived `SECRET_KEY` if unset)
- **Transactional Email (Receipts, Password Reset Links & Alerts — Password-based Auth, No OTP)**:
  - `RESEND_API_KEY` + `SMTP_FROM_EMAIL`, or `SENDGRID_API_KEY`, or `SMTP_HOST` / `SMTP_PORT` / `SMTP_USERNAME` / `SMTP_PASSWORD`
- **Background Web Push Notifications**:
  - `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT`
- **Optional SMS / WhatsApp Order Alerts**:
  - `SMS_PROVIDER=twilio` with `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, `TWILIO_FROM_NUMBER`

### Mobile App Build (`mobile/`)
- Configure `EXPO_PUBLIC_API_URL=https://collegebites-smart-campus.vercel.app/api/v1` and `EXPO_PUBLIC_WEB_URL=https://collegebites-smart-campus.vercel.app` (never embed Razorpay secrets).

## 4. Safe Migration & Deployment Runbook

1. **Database Backup & Linear Alembic Upgrade**:
   ```bash
   pg_dump --format=custom --no-owner "$DATABASE_URL_UNPOOLED" -f backup_pre_deploy.dump
   cd backend
   alembic upgrade head
   ```
   Current Alembic head: **`6e7f8a9b0c1d`** (`6e7f8a9b0c1d_customer_qr_expiry_and_delay_extension.py`, revising `5d6e7f8a9b0c`).
   - Run this migration before deploying application code.
   - Serverless startup verifies the Alembic head and required compatibility structures read-only; it does not run migrations or schema DDL. It fails startup on a mismatch.
   - The database revision can be checked with `cd backend && alembic current`; migration history can be checked with `alembic heads`.
2. **Automated Verification Gates**:
   - Backend: `cd backend && pytest` (against PostgreSQL)
   - Frontend: `cd frontend && npm run typecheck && npm run test && npm run build`
   - Mobile: `cd mobile && npm run typecheck`
3. **Post-Deploy Production Smoke Checks**:
   - `GET /health` → `200 OK`
   - `GET /api/v1/board` → `200 OK` (PII-free Counter 1 & Counter 2 live pickup display)
   - `GET /api/v1/payments/razorpay/config` → `200 OK` without exposing secrets
   - `GET /api/owner/analytics/overview`, `/advanced`, `/export/pdf`, `/export/excel` → `200 OK` for `COLLEGE_OWNER` and `403` for non-owner roles
   - `GET /sw.js` → serves `collegebites-shell-v12`
