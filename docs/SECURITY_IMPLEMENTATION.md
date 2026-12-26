# CampusBite AI / CollegeBites — Security Implementation Guide

This document maps concrete security controls to their implementation files in the repository.

## 1. Zero-Trust Authorization & RBAC

- **Core Guard Module**: [permissions.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/core/permissions.py)
  - `get_current_principal`, `require_roles`, `require_permissions`, `require_role_or_permission`, `require_college_owner`.
  - DB-backed `SessionRecord` revocation check on every request (with short 2s L1 / 30s cache invalidated immediately on logout, password reset, email change, or emergency revocation).
  - Strict `COLLEGE_OWNER` isolation: token scope `owner_analytics` blocks access to all non-`/api/owner/*` routes with HTTP `403`.
  - Canteen and counter isolation via `enforce_canteen_scope`, `scoped_canteen_for_principal`, and `scoped_counter_for_principal`.
- **Public Registration Lock**: [routes.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/api/auth/routes.py) ignores attacker-supplied `role_names` or `user_kind` and unconditionally assigns `["customer"]`.
- **WebSocket Auth**: [routes.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/api/ws/routes.py) authenticates JWTs and enforces order ownership, canteen scope, and user room ownership, closing unauthorized sockets with `1008 Policy Violation`.

## 2. Identity, Passwords & Privileged MFA

- **Hashing & Tokens**: [security.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/core/security.py)
  - `argon2` (`argon2-cffi`) via `passlib.context.CryptContext`.
  - HMAC-SHA256 hashed single-use password reset tokens (`password_reset_tokens`).
  - Access tokens (30 min), rotating refresh tokens (14 days) with `replaced_by_jti` replay tracking.
- **TOTP MFA**: [mfa.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/core/mfa.py)
  - Pure stdlib RFC 6238 TOTP (6 digits, 30s window, `hmac.compare_digest` verification).
  - Fernet-encrypted TOTP secrets (`mfa_secret_encrypted`, `mfa_pending_secret_encrypted`).
  - 8 single-use recovery codes stored as HMAC-SHA256 hashes.
  - Mandatory for `COLLEGE_OWNER` and `super_admin` when `PRIVILEGED_MFA_REQUIRED=true`.
- **Portal Enforcement**: `/login`, `/register`, `/student`, `/student/dashboard` vs hidden `/staff-access` and `/secure-admin-access` with server-side `portal` validation and `Cache-Control: no-store` on auth responses.
- **First-Login Rotation & Admin Controls**: `users.must_change_password`, `ForcePasswordChangeModal.tsx`, and Super Admin endpoints for email update, password reset, session listing/revocation, login activity review, and MFA reset.

## 3. API, Web, File Upload & SSRF Protections

- **Security Headers**: [security_headers.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/middleware/security_headers.py), [vercel.json](file:///c:/Users/HP/Desktop/Collegebites-main/vercel.json), [config/environment/vercel/vercel.json](file:///c:/Users/HP/Desktop/Collegebites-main/config/environment/vercel/vercel.json), and [_headers](file:///c:/Users/HP/Desktop/Collegebites-main/frontend/public/_headers)
  - `X-Content-Type-Options: nosniff`
  - `X-Frame-Options: DENY`
  - `Referrer-Policy: strict-origin-when-cross-origin`
  - `Strict-Transport-Security: max-age=31536000; includeSubDomains; preload`
  - `Permissions-Policy`
  - `X-Permitted-Cross-Domain-Policies: none`
  - `Cross-Origin-Opener-Policy: same-origin-allow-popups`
  - `Cross-Origin-Resource-Policy: same-site` (API)
  - API `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'`
  - Default API `Cache-Control: private, no-store`
- **Safe Error Handling**: Global FastAPI exception handler in [main.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/main.py) logs redacted exception details server-side and returns strictly `{"detail": "Internal server error", "request_id": "..."}`.
- **Campus-NAT-Aware Rate Limiting**: [rate_limit.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/core/rate_limit.py) keys authenticated users by `user:<id>`, guests by `guest:<sid>`, and unauthenticated callers by forwarded IP so shared campus Wi-Fi does not starve unrelated students.
- **SSRF Protection**: [url_safety.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/core/url_safety.py) validates outbound webhook URLs (`sms_provider.py`), rejecting `localhost`, `.local`, `.internal`, cloud metadata hosts, embedded credentials, non-HTTP(S) schemes (HTTPS-only in production), RFC1918/loopback/link-local/reserved IPs (both literal and DNS-resolved), and disables HTTP redirects (`follow_redirects=False`). Custom QR HTTP client also enforces `follow_redirects=False`.
- **File Upload Hardening**:
  - Menu item images ([menus/routes.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/api/menus/routes.py)): 512 KB cap, Pillow `verify()` validation, allowlisted PNG/JPEG/WEBP only, stored as validated data URI (no executable filesystem write).
  - Menu CSV import ([menus/routes.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/api/menus/routes.py)): 2 MB cap, non-empty check, `.csv` extension enforcement, strict UTF-8 decoding.
  - Timetable import ([campus_intelligence/routes.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/api/campus_intelligence/routes.py)): 2 MB cap, non-empty check, allowlisted `.csv`, `.txt`, `.xlsx` extensions only, canteen-scoped reads.
- **SQL Injection & XSS Protection**:
  - SQLAlchemy ORM parameterized queries across the application.
  - Backup restore `target_schema` validated against strict regex `^[A-Za-z_][A-Za-z0-9_]{0,62}$` before `SET LOCAL search_path`.
  - Static frontend scan found **zero** uses of `dangerouslySetInnerHTML`, `.innerHTML=`, `.outerHTML=`, `document.write(`, `eval(`, or `new Function(`.

## 4. Security Monitoring & Secret Redaction

- **Log & Audit Redaction**: [logging.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/core/logging.py) scrubs JWTs, Bearer headers, `rzp_live_`/`rzp_test_` keys, DB/Redis URL passwords, MFA secrets, TOTP codes, recovery codes, and password keys.
- **Security Monitor Backend**: [security_service.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/services/security_service.py) & [routes.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/api/security/routes.py)
  - Tracks open alerts, high/critical alerts, failed & successful logins (24h), locked accounts, invalid QR scans, duplicate handover attempts, webhook/payment errors, unauthorized access alerts, DB errors, privileged account changes, and active session counts.
  - Super Admin emergency kill switch: `POST /api/v1/security/emergency/revoke-all-sessions` (requires exact confirmation phrase `"REVOKE ALL SESSIONS"`, logs critical `SecurityAlert` + `AuditLog`, invalidates auth cache).
- **Security Monitor UI**: [SecurityMonitorPanel.tsx](file:///c:/Users/HP/Desktop/Collegebites-main/frontend/src/pages/admin/components/SecurityMonitorPanel.tsx) exposes all metrics, locked account unlock controls, alert resolution workflow, QR/login/audit explorers, and the Super Admin-only emergency session revocation panel.

## 5. CI/CD Security Workflows

- [security.yml](file:///c:/Users/HP/Desktop/Collegebites-main/.github/workflows/security.yml) defines automated `gitleaks` secret scanning, `pip-audit` for Python dependencies, and `npm audit --audit-level=high` for frontend, mobile, and E2E packages (currently blocked by external GitHub account billing lock on `purnasai1807-lgtm`).
