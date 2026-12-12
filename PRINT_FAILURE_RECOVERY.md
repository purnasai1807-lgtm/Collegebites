# Print Failure Recovery

Supported states include pending, queued, printing, paused, completed, failed, printer-offline, out-of-paper, outcome-unknown and retry-scheduled behavior.

The agent reports exact offsets for compatible transports. Heartbeats recover paused jobs after paper and connectivity return. An uncertain outcome requires staff verification and does not trigger blind resend.
