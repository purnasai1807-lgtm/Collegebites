# Print Recovery Test Report

## Implemented Print Reliability & Recovery Capabilities

- **Dual Automatic Receipt Dispatch**: Payment verification atomically creates separate idempotent `customer_receipt` (routed to `department='counter'` printers) and `kitchen_receipt` (routed to `department='kitchen'` printers) jobs. Kitchen copies embed Kitchen QR (`CBK.`) and omit private customer phone numbers and payment references.
- **Durable Print Attempts & Delivery Assurance**: Added `print_attempts` table + migration `8b9c0d1e2f3a` and explicit `delivery_stage` (`queued` → `accepted` → `transmitted` → `completed` → `confirmed` / `uncertain`), `completion_confirmed`, `confirmation_source`, `failure_code`, and `last_successful_print_at`.
- **Hardware Error Detection**: ESC/POS `DLE EOT 1/2/3/4` status parsing detects `out_of_paper`, `cover_open`, `paper_jam`, `cutter_error`, `thermal_error`, and `printer_offline` pre-segment and post-print.
- **Background Recovery & Restart Survival**: Non-serverless startup and background worker loop automatically run `recover_stale_print_jobs` and `process_retryable_network_print_jobs` with capped exponential backoff and non-blocking FIFO selection. Local Print Agent (`print-agent/print_agent.py`) persists in-flight checkpoints in `SpoolStateStore` to recover safely after crashes/restarts.
- **Reconciliation & Controlled Reprints**: `POST /api/v1/printing/jobs/{job_id}/reconcile` supports audited `confirm_printed`, `authorized_reprint` (stamping `DUPLICATE COPY / REPRINT #N` without creating orders/payments), and manager-only `cancel`. `POST /api/v1/printing/printers/{printer_id}/probe` checks live printer hardware status.
- **Unified Print Management Dashboard**: Displays both Customer and Kitchen receipts/printers, attempt histories (`GET /api/v1/printing/jobs/{job_id}/attempts`), live status probes, and reconciliation controls.

## Automated Verification Results

- `backend/tests/test_offline_and_printing_resilience.py` — **5 passed** (hardware error decoding, kitchen privacy, counter vs kitchen printer routing, disconnected-before-print recovery, `outcome_unknown` reconciliation, unauthorized access blocks, backend restart recovery, non-blocking queue, simultaneous orders, print-agent crash recovery).
- `backend/tests/test_auto_kitchen_printing.py` — **1 passed** (idempotency, unpaid blocking, mid-receipt paper exhaustion pause & exact-offset resume, controlled reprint).
- `backend/tests/test_phase5_tokens_qr_receipts_printing.py` — **1 passed**.
- `backend/tests/test_phase8_dual_qr_receipt_printing.py` — **1 passed**.
- `alembic heads` — single head `8b9c0d1e2f3a`.

## Hardware Notes

Physical USB, serial, and TCP/9100 thermal printer behavior (such as printer-specific DLE EOT timing and physical cutter jams) should be verified on target campus thermal printer models during on-site commissioning.
