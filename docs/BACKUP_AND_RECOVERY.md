# CampusBite AI / CollegeBites — Backup & Disaster Recovery

## 1. Built-In Encrypted Backup Engine

Implemented in [backup_service.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/services/backup_service.py) and exposed exclusively to `super_admin` and `college_admin` via [routes.py](file:///c:/Users/HP/Desktop/Collegebites-main/backend/app/api/backups/routes.py) and `BackupRecoveryPanel.tsx`.

- **Format**: JSON bundle (`format_version: "1.0"`) → `gzip` compression → `SHA-256` checksum → `Fernet` (`AES-128-CBC + HMAC-SHA256`) encryption.
- **Key Management**: Uses dedicated `BACKUP_ENCRYPTION_KEY` when configured; otherwise derives a Fernet key via SHA-256 from `SECRET_KEY`. **Set a dedicated `BACKUP_ENCRYPTION_KEY` in production** and store a copy offline so backups survive `SECRET_KEY` rotation.
- **Sensitive Data Exclusion**:
  - Excluded tables: `sessions`, `refresh_tokens`, `password_reset_tokens`, `backup_records`, `backup_settings`, `recovery_logs`.
  - Redacted columns: `users.password_hash`, `orders.guest_access_token_hash`.
  - Nested JSON keys containing `secret`, `password`, `private_key`, `token_hash`, `razorpay_signature`, or `client_secret` are scrubbed to `[REDACTED]`.
- **Storage**: Stored encrypted in `backup_records.payload_encrypted` (with best-effort mirror to temp directory when filesystem is writable) and downloadable via `GET /api/v1/backups/{backup_id}/download` with `X-Backup-Checksum-SHA256`.

## 2. Integrity Verification & Restore Workflow

1. **Verify Backup** (`POST /api/v1/backups/{backup_id}/verify`):
   - Decrypts archive, verifies SHA-256 checksum matches stored record, validates manifest JSON structure, and asserts zero `users.password_hash` values leaked into the archive.
   - Raises a `critical` `backup_integrity_failed` `SecurityAlert` if verification fails.
2. **Dry-Run Restore** (`POST /api/v1/backups/{backup_id}/restore`, `{"dry_run": true}`):
   - Decrypts, validates checksum, and confirms every table/column matches current SQLAlchemy schema compatibility without modifying live tables.
3. **Live Restore** (`POST /api/v1/backups/{backup_id}/restore`, `{"dry_run": false, "confirmation_phrase": "CONFIRM PRODUCTION RESTORE"}`):
   - Requires exact confirmation phrase.
   - Automatically captures a `pre_restore` safety backup before touching live tables.
   - Executes inside a single transaction, deletes children before parents, re-inserts parents before children, and resyncs PostgreSQL sequences (`order_number_seq`, `invoice_number_seq`).
   - Validates `target_schema` identifier strictly against `^[A-Za-z_][A-Za-z0-9_]{0,62}$` to prevent SQL injection.
4. **Retention Policy**:
   - Configurable `auto_backup_enabled`, `frequency_hours` (1–168), `retention_days` (1–365), and `max_backups` (2–200).
   - Always retains at least the single newest valid backup regardless of age.

## 3. Recommended External / Off-Site DR Setup

Because in-database encrypted backups share the same Neon cluster as production data, complete disaster recovery requires **independent off-site backups**:

1. **Neon PITR / Branching**: Enable Neon Point-in-Time Restore and keep a tested restore-branch procedure.
2. **Independent Encrypted Copy**: Periodically download `.cbk.enc` bundles via `/api/v1/backups/{id}/download` (or schedule `pg_dump` encrypted with `age`/`gpg`) to separate cloud object storage (e.g., Cloudflare R2 or AWS S3 with Object Lock / versioning).
3. **Quarterly Restore Drill**: Restore an encrypted bundle into an isolated staging Neon branch or local PostgreSQL instance and verify row counts, order/receipt history, and login functionality (note: users must reset passwords after restoring from a bundle because `password_hash` is intentionally redacted).
