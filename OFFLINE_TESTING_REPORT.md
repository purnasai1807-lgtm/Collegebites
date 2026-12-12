# Offline Testing Report

## Implemented test hooks

- Web offline cache and mutation queue tests exist.
- Mobile cache/store tests exist.
- PWA shell registration exists.

## Required physical/runtime scenarios

- Disconnect during menu browsing.
- Disconnect during cart mutation.
- Save and restore order intent.
- Reconnect and verify idempotent checkout submission.
- Verify no unpaid QR/token is issued.

These scenarios require an executable Expo/browser environment and were not completed in this pass.
