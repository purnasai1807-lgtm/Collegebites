# CampusBite AI / CollegeBites — Security Architecture

This document describes the production security architecture across the frontend SPA, FastAPI backend, Neon PostgreSQL database, edge deployment platforms (Vercel and Cloudflare), and payment integrations.

## 1. High-Level Trust Boundaries

```text
Student / Staff / Owner Browser or Android App
        │  HTTPS (HSTS, TLS 1.2/1.3)
        ▼
Edge Layer (Vercel Edge / Cloudflare Pages & Workers)
  - Security headers: X-Content-Type-Options, X-Frame-Options: DENY,
    Referrer-Policy, Permissions-Policy, COOP, X-Permitted-Cross-Domain-Policies
  - Static asset caching only; API routes default to private, no-store
        │
        ▼
FastAPI Backend (`backend/app/main.py`)
  - RequestObservabilityMiddleware (correlation X-Request-ID)
  - SecurityHeadersMiddleware (API CSP default-src 'none', CORP same-site, HSTS, no-store)
  - PureASGIRateLimitMiddleware (campus-NAT-aware user/guest/IP buckets)
  - CORSMiddleware (strict explicit allowlist, credentials enabled)
  - Global safe unhandled exception handler (no stack traces or secrets returned)
        │
        ├── Zero-Trust Auth & RBAC (`app/core/permissions.py`)
        │     • Short-lived JWT access tokens (30m) + rotating refresh tokens (14d)
        │     • DB-backed `SessionRecord` revocation (not stateless-only)
        │     • Strict `COLLEGE_OWNER` token-scope isolation (`/api/owner/*` only)
        │     • Role & permission checks enforced on every protected backend endpoint
        │     • Object-level & canteen/counter scoping
        │
        ├── Identity & MFA (`app/core/security.py`, `app/core/mfa.py`)
        │     • Argon2id password hashing via Passlib
        │     • RFC 6238 TOTP MFA required for `COLLEGE_OWNER` & `super_admin`
        │     • Fernet-encrypted TOTP secrets + single-use HMAC-SHA256 recovery codes
        │     • Separate public student (`/login`, `/register`, `/student`) and private
        │       staff/admin (`/staff-access`, `/secure-admin-access`) portals
        │     • Brute-force lockout (5 failures → 15 min HTTP 423 lockout)
        │     • First-login forced password rotation (`must_change_password`)
        │
        ├── Payment Isolation (`app/api/payments/`, `app/payments/custom_qr/`)
        │     • Razorpay integration preserved untouched (server-side signature verify + webhook HMAC)
        │     • Custom Dynamic UPI QR module fully isolated (`CUSTOM_QR_ENABLED=false` fail-closed)
        │     • Server-calculated totals, amount/currency verification, atomic daily IST tokens
        │
        ├── Local Print Agent Auth (`X-Print-Agent-Id` + `X-Print-Agent-Token`)
        │
        └── Durable Data Layer
              • Neon PostgreSQL (TLS, SQLAlchemy parameterized queries, PgBouncer-safe pooling)
              • Redis (optional acceleration; never sole source of truth for orders/print jobs)
              • Encrypted DR backup vault (`fernet-aes128-hmac-sha256` + SHA-256 checksum)
```

## 2. Role Hierarchy & Portal Segregation

| Role | Portal | Scope | MFA Required |
| --- | --- | --- | --- |
| `customer` (Student) | `/login`, `/register`, `/student`, `/student/dashboard` | Own profile, cart, orders, receipts, invoices, support tickets only | No |
| `cashier` | `/staff-access` | Assigned canteen/counter POS, order lookup, counter payment, pickup handover | Optional |
| `kitchen_staff` | `/staff-access` | Assigned canteen kitchen queue, preparation updates, wastage | Optional |
| `pickup_staff` | `/staff-access` | Assigned canteen/counter QR/token verification and handover | Optional |
| `inventory_manager` | `/staff-access` | Stock, suppliers, purchase orders, traceability | Optional |
| `food_safety_inspector` | `/staff-access` | Hygiene, temperature, expiry compliance, traceability | Optional |
| `canteen_manager` | `/staff-access` | Assigned canteen operations, menu, staff, reports, security alerts | Optional |
| `college_admin` | `/secure-admin-access` | College-wide operations, users, backups, security monitor | Optional |
| `super_admin` | `/secure-admin-access` | Full platform admin, MFA reset, emergency session revocation | **Yes** |
| `COLLEGE_OWNER` | `/secure-admin-access` / `/owner/login` | Strictly read-only `/api/owner/*` analytics | **Yes** |

## 3. Defense-in-Depth Layers

1. **Network & Edge**: HTTPS enforced via HSTS (`max-age=31536000; includeSubDomains; preload`), explicit CORS allowlist, Cloudflare/Vercel edge protection.
2. **Input & Transport Safety**: Pydantic schema validation across request bodies/queries, SSRF URL guard (`app/core/url_safety.py`) blocking private/loopback/metadata IPs and disabling redirects on outbound webhooks, upload magic-byte/format/size checks.
3. **Authentication & Sessions**: Argon2id hashing, rotating refresh tokens, server-side session revocation, account lockout, MFA challenge JWTs (5-min expiry), emergency global revocation.
4. **Authorization**: Deny-by-default RBAC dependencies on every sensitive endpoint, canteen/counter tenant isolation, student ownership checks, immutable `COLLEGE_OWNER` read-only session scope.
5. **Cryptography & Logging**: `HMAC-SHA256` signed pickup QR (`CBQR.*`) and kitchen QR (`CBK.*`) tokens, `redact_secrets_in_text()` and `scrub_sensitive_data()` preventing passwords, JWTs, Razorpay keys, MFA secrets, recovery codes, or DB credentials from entering logs or audit payloads.
6. **Production Fail-Closed Startup**: `Settings.validate_production_secrets()` aborts production boot if default/short `SECRET_KEY`, `QR_SIGNING_SECRET`, `CRON_SECRET`, or non-live/missing Razorpay secrets are detected.
