# CampusBite AI / CollegeBites — Incident Response Playbook

## 1. Severity Classification

| Severity | Examples | Response Target | Escalation |
| --- | --- | --- | --- |
| **Critical (P1)** | Compromised `super_admin`/`COLLEGE_OWNER` credential, payment webhook forgery, leaked DB/Razorpay secret, unauthorized bulk data access | Immediate (< 15 min) | Super Admin + College Owner |
| **High (P2)** | Sustained brute-force lockout campaign, repeated duplicate QR handover attempts, backup failure/integrity mismatch | < 1 hour | Super Admin + College Admin |
| **Medium (P3)** | Isolated tampered QR scans, suspicious new-IP privileged login, moderate dependency advisory | < 1 business day | College Admin |
| **Low (P4)** | Single failed login typo, stale print job retry | Next operational review | Canteen Manager |

## 2. Immediate Containment Actions (Built-In)

1. **Emergency Global Session Revocation (Super Admin only)**:
   - Open Admin Console → **Security Monitor** → **Incident Response: Emergency Session Revocation**.
   - Enter exact confirmation phrase `REVOKE ALL SESSIONS` and an incident reason.
   - Or invoke `POST /api/v1/security/emergency/revoke-all-sessions` with Super Admin JWT and `{"confirmation_phrase": "REVOKE ALL SESSIONS", "keep_current_session": true, "reason": "<incident>"}`.
   - Effect: immediately revokes every other `SessionRecord` and `RefreshToken`, evicts auth cache entries, emits a `critical` `SecurityAlert`, and writes `security.emergency_sessions_revoked` to `AuditLog`.
2. **Targeted User Session Revocation & Deactivation**:
   - Use Admin Users panel (`POST /api/v1/admin/users/{id}/sessions/revoke-all`) and set `is_active = false` for the compromised account.
3. **Reset Compromised MFA**:
   - Super Admin uses `POST /api/v1/admin/users/{id}/mfa/reset`, which clears TOTP secret/recovery codes and forces re-enrollment on next login.
4. **Unlock Falsely Locked Legitimate Account**:
   - Use **Security Monitor → Locked Accounts → Unlock Account** (`POST /api/v1/security/users/{id}/unlock`).

## 3. Credential Rotation Procedures

| Credential | Where to Rotate | Follow-Up |
| --- | --- | --- |
| `SECRET_KEY` | Vercel + Cloudflare env vars | Automatically invalidates all existing JWTs and requires MFA re-enrollment (`_fernet()` derives from `SECRET_KEY`) |
| `QR_SIGNING_SECRET` | Vercel + Cloudflare env vars | Existing uncollected QR codes must be reissued/reprinted |
| `BACKUP_ENCRYPTION_KEY` | Vercel + Cloudflare + offline vault | Keep old key offline to decrypt historical archives until retention expires |
| `CRON_SECRET` | Vercel + Cloudflare env vars | Update hourly maintenance schedule header if external caller used |
| `DATABASE_URL` | Neon PostgreSQL Console → Roles | Update Vercel/Cloudflare env vars; redeploy immediately |
| `RAZORPAY_KEY_SECRET` / `RAZORPAY_WEBHOOK_SECRET` | Razorpay Dashboard → Settings → API Keys / Webhooks | Update deployment env vars; verify live webhook delivery |

## 4. Investigation & Audit Trail Preservation

- Query **Security Monitor → Audit Log Explorer** (`/api/v1/security/audit-logs`) filtered by `action`, `ip_address`, `actor_user_id`, and date range.
- Query **Login Attempts** (`/api/v1/security/login-attempts`) and **QR Verification Events** (`/api/v1/security/qr-events`).
- Preserve raw timestamps, request IDs (`X-Request-ID`), and Vercel/Cloudflare logs before rotating or purging anything.
- Never paste plaintext secrets, JWTs, or personal student data into tickets or chat logs.

## 5. Recovery & Post-Incident Review

1. Verify system health via `/health` and `/health/ready`.
2. If data integrity is in question, follow [BACKUP_AND_RECOVERY.md](file:///c:/Users/HP/Desktop/Collegebites-main/BACKUP_AND_RECOVERY.md) using a **dry-run** first.
3. Resolve the alert in Security Monitor with concise root-cause notes (`POST /api/v1/security/alerts/{id}/resolve`).
4. Document timeline, blast radius, control gaps fixed, and regression tests added before closing the incident.
