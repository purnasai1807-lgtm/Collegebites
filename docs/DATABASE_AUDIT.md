# Database Audit

## Existing strengths

- Neon pooled connection support and per-instance pool limits.
- Composite indexes on order, payment, menu, cart, notification and queue paths.
- Unique order number, idempotency key, payment provider and print job constraints.
- Pickup slot and order row locking.
- Read-only and staff-scoped pagination.

## Added structure

- `local_transaction_journal` records campus-edge synchronization records.
- Authority/reference uniqueness prevents duplicate local journal submission.
- Journal payload hashes preserve tamper-evident integrity evidence.

## Migration

`7a8b9c0d1e2f_local_transaction_journal.py`
