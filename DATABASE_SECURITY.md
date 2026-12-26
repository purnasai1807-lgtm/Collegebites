# CampusBite AI / CollegeBites — Database Security

## 1. Hosting & Transport Encryption

- **Database Engine**: Neon PostgreSQL (`collegebites-smart-campus`).
- **Encryption in Transit**: Managed Neon connection URLs enforce TLS (`sslmode=require`). Local tests run strictly against an isolated local SQLite test database.
- **Driver & Pooling** ([database.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/core/database.py)):
  - Automatic detection of Neon PgBouncer/pooled URLs (`-pooler.`, `pgbouncer=true`, `:6543/`) disables server-side prepared statements (`prepare_threshold=None`) and skips incompatible startup `options`.
  - Bounded QueuePool per warm serverless instance caps total open connections and prevents exhaustion.
  - Statement timeout (`DB_STATEMENT_TIMEOUT_MS=30000`) mitigates runaway queries on unpooled connections.
  - `get_db()` guarantees rollback on exceptions and session close in `finally`.

## 2. Query Safety & SQL Injection Prevention

- All application reads and writes use SQLAlchemy 2.0 parameterized ORM queries (`select(...)`, bound values).
- Dynamic DDL in `schema_sync.py` uses strictly hardcoded internal table/column definitions (never user input).
- Backup restore schema switching in [backup_service.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/services/backup_service.py) validates `target_schema` against `^[A-Za-z_][A-Za-z0-9_]{0,62}$` before executing `SET LOCAL search_path`.
- Static code scan verified zero dynamic `text(f"...")` or string-concatenated queries accepting external input.

## 3. Sensitive Data Protection at Rest

| Data Type | Storage Mechanism |
| --- | --- |
| User passwords | Argon2id hash (`users.password_hash`) — never plaintext |
| MFA TOTP secrets | Fernet AES-128-CBC + HMAC-SHA256 encrypted (`users.mfa_secret_encrypted`) |
| MFA recovery codes | HMAC-SHA256 hashes (`users.mfa_recovery_codes_hashes`), single-use |
| Password reset tokens | HMAC-SHA256 hashes (`password_reset_tokens.token_hash`), single-use, 30-min expiry |
| Refresh tokens | SHA-256 hashes (`refresh_tokens.token_hash`) with `replaced_by_jti` rotation tracking |
| Pickup & kitchen QR tokens | HMAC-signed format (`CBQR.*` / `CBK.*`) stored strictly as SHA-256 hashes |
| Encrypted backups | `fernet-aes128-hmac-sha256` with gzip compression + SHA-256 integrity checksum; `password_hash`, `guest_access_token_hash`, `sessions`, `refresh_tokens`, and `password_reset_tokens` strictly excluded/redacted |

## 4. Integrity Constraints & Concurrency Safety

- Unique constraints protect daily business-date sequences:
  - Daily orders (`CB-YYYYMMDD-NNNNN`): unique `(business_date, daily_order_sequence)`
  - Daily receipts (`REC-YYYYMMDD-NNNNNN`): unique `(business_date, daily_receipt_sequence)`
  - Daily pickup tokens (`CB-YYYYMMDD-NNN`): `daily_token_counters` atomic PostgreSQL upsert + unique `(token_business_date, daily_token_number)` and unique `token_id`.
- `user_roles`, `role_permissions`, `user_permissions` enforce unique pair constraints.
- Redis is **never** the sole source of truth for orders, payments, tokens, or print jobs.

## 5. Browser Exposure & Least Privilege

- Database credentials (`DATABASE_URL`, `DATABASE_URL_UNPOOLED`) exist strictly in server runtime environment variables; never exposed to `VITE_*` variables or API responses.
- **Recommended External Configuration (Neon Console)**:
  - Create a dedicated least-privilege application role (DML only: `SELECT`, `INSERT`, `UPDATE`, `DELETE`) separate from the migration/DDL owner role (`DATABASE_URL_UNPOOLED`).
  - Enable Neon IP Allow List where static egress IPs are used, and verify Neon Point-in-Time Restore (PITR) retention matches institutional compliance policy.
  - Ensure `BACKUP_ENCRYPTION_KEY` is explicitly configured in production env vars rather than falling back to a key derived from `SECRET_KEY`.
