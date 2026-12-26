"""Errors of the Graph mail transport: not configured, and rejected by Graph.

Moved from login/email_azure.py unchanged.
"""

class EmailNotConfigured(RuntimeError):
    """Raised internally when Graph credentials are absent."""


class EmailSendError(RuntimeError):
    """Raised when Graph rejected the send."""
