# Print Queue Design

Print jobs are persisted in `receipt_print_jobs` with unique idempotency keys. Jobs preserve receipt snapshots, payload checksums, printer assignments, checkpoints and retry counts.

The print agent atomically claims FIFO kitchen jobs and reports progress, pause, completion or failure. Independent customer/kitchen jobs prevent one printer failure from affecting order confirmation.
