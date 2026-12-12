# Incomplete Receipt Recovery

When supported by the printer protocol, the original job resumes from a checkpoint. For OS-spooler and transports without resume guarantees, the job is requeued as a controlled reprint with the original order identity.

Partially printed output is never marked completed. A marked duplicate/reprint copy preserves the original order number and job history.
