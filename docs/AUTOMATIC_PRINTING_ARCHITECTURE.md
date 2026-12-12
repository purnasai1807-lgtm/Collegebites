# Automatic Printing Architecture

After payment confirmation, backend creates a canonical immutable receipt and independent customer and kitchen print jobs. Printing never blocks payment/order confirmation.

Existing integrations support ESC/POS network, USB/serial/local agents and OS-spooler fallback. Browser printing remains a fallback and cannot provide silent universal hardware control.
