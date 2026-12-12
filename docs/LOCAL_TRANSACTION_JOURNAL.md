# Local Transaction Journal

Table: `local_transaction_journal`

Fields include:

- authority identifier
- local and optional cloud reference
- record type and status
- payload JSON and SHA-256 hash
- optional order/payment foreign keys
- synchronization time
- conflict reason

This record is for approved campus-edge reconciliation only. It never changes payment verification semantics.
