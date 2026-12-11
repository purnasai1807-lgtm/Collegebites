# CollegeBites Architecture

## 1. System Overview
CollegeBites is a modular monolith platform built for **one college** with multiple operational locations (Main Canteen, Snacks Counter, Juice Counter, Bakery Counter, Food Court, multiple Kitchens, Pickup Counters, Tables, and optional Self-Service Kiosks).

## 2. Core Principles
1. **Backend Source of Truth**: Every price, variant surcharge, add-on price, loyalty redemption, tax, slot capacity, payment status, pickup token, QR verification, and handover state transition is computed and validated strictly on the backend.
2. **Strict No-Refund Model**: CollegeBites never exposes refund endpoints, refund workflows, or refund balances. Cancelled or rejected paid orders retain their immutable payment transaction record; any exceptional financial adjustment occurs outside the software via the college finance office.
3. **Payment-Before-Token**: Pickup tokens, QR verification codes, and paid receipts are created ONLY inside an atomic database transaction AFTER backend payment confirmation (Razorpay signature/API verification, Razorpay HMAC webhook, or Cashier counter payment authorization).
4. **Atomic Concurrency Safety**:
   - Pickup token generation locks `order_token_sequences` with `SELECT ... FOR UPDATE`.
   - Pickup slot reservations lock `pickup_slots` + Redis capacity counters.
   - Handover locks `orders` with `SELECT ... FOR UPDATE` + unique constraint on `order_handover_records(order_id)` so duplicate collection is impossible.
   - Inventory deduction records idempotent `stock_movements`.
5. **Immutable Historical Receipts**: Receipts snapshot college metadata, canteen/counter details, masked customer info, every ordered item, variant, customizations, add-ons, unit price, line total, tax, discount, and total paid at order creation.

## 3. Application Topology
- **Backend (`backend/`)**: FastAPI + Pydantic v2 + SQLAlchemy 2 + PostgreSQL + Alembic + Redis + Celery + WebSockets.
- **Web App (`frontend/`)**: React + TypeScript + Vite + Tailwind CSS + shadcn/ui components + React Router + TanStack Query + Zustand + Axios + React Hook Form + Zod + Recharts + Framer Motion.
- **Mobile App (`mobile/`)**: React Native + Expo + TypeScript + Expo Router + TanStack Query + Zustand + SecureStore + Expo Camera + Expo Notifications.

## 4. End-to-End Core Flow
```
Customer / Guest / QR Scan / Walk-in POS
  -> Cart & Server-Side Pricing Calculation
  -> Slot & Stock & Opening Hours Validation
  -> Pending Order + Payment Request (Razorpay or Cash at Counter)
  -> Backend Payment Verification / Webhook Signature Verification
  -> Atomic Order Confirmation + Unique Pickup Token + Secure Signed QR + Complete Receipt Snapshot
  -> Real-time WebSocket Push -> Kitchen Display System (KDS)
  -> Kitchen: ACCEPTED -> PREPARING -> READY -> Live Token Display Board
  -> Pickup Counter: Scan QR or Manual Token -> Verify Payment/Canteen/Counter/READY/Uncollected
  -> Separate Handover Confirmation -> COMPLETED + Audit Log
```

## 5. Runtime Observability and Redis Degradation
- `X-Request-ID` and `X-Response-Time-Ms` are attached to HTTP responses. The backend keeps a bounded, process-local 15-minute request sample and exposes request/error counts and p50/p95/p99 latency through the role-protected `/api/v1/admin/health` endpoint.
- These API metrics are per process and are reset on restart; they are not a replacement for centralized telemetry or alerting and must not be interpreted as fleet-wide production measurements.
- `/health/ready` and `/api/v1/admin/health` distinguish a connected external Redis service, an in-memory fallback, and an unavailable configured Redis service. PostgreSQL remains the source of truth; a Redis fallback is observable degradation, not a payment/order success signal.

## 6. Serverless Startup and Migration Safety
- Vercel/AWS serverless startup performs a read-only Alembic revision and compatibility check. It fails startup when the deployed database is not at the current migration head; deploys must run `alembic upgrade head` before serving traffic.
- Serverless cold starts do not run Alembic upgrades, idempotent schema DDL, default-owner provisioning, or event recovery. Scheduled `/api/v1/admin/maintenance/run` owns recovery and maintenance in that environment. Non-serverless startup retains the existing legacy schema synchronization and startup recovery behavior.

## 7. Mobile Startup and Polling
- Mobile state hydration restores local session and cached read-only data before starting best-effort session validation. A network timeout no longer keeps the launch splash visible; server authorization remains authoritative for protected requests.
- Mobile menu and category refresh intervals are 120 seconds and 300 seconds; canteen status refreshes every 60 seconds. Order-list polling runs every 15 seconds only while online and a live order exists, and pauses in the background.
