# Cloud/Local Synchronization Design

The `local_transaction_journal` migration provides durable edge records. Synchronization must use:

- Unique authority/local-reference keys.
- Payload SHA-256 hashes.
- Idempotent cloud submission.
- Cloud reference confirmation.
- Conflict state without automatic overwrite.
- Pending print-job retention.

No browser or Android app becomes a trusted local transaction authority.
