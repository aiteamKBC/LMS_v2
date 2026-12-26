"""CSV export values: formula-injection guard, business-time timestamps and readable labels.

Moved from login/monthly_email_analytics.py unchanged.
"""
from login.monthly_email_reporting.domain.report_rules import BUSINESS_TZ


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def csv_safe(value):
    """Neutralise spreadsheet formula injection (OWASP CSV injection guidance)."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    text = str(value)
    if text.startswith(_FORMULA_PREFIXES):
        return "'" + text
    return text


def _local(value):
    """An instant as Europe/London wall time, for a human-read spreadsheet."""
    if value is None:
        return ""
    return value.astimezone(BUSINESS_TZ).strftime("%Y-%m-%d %H:%M:%S %Z")


OPEN_STATE_LABELS = {
    "opened": "Opened (pixel recorded)",
    "not_opened": "No recorded open",
    "not_tracked": "Not tracked",
    "not_applicable": "Not applicable (not sent)",
}
OUTCOME_LABELS = {
    "sent": "Accepted by Gmail",
    "retry_scheduled": "Failed - retry scheduled",
    "failed": "Failed (final)",
    "uncertain": "Uncertain (not retried)",
    "skipped": "Skipped",
    "pending": "Pending",
    "processing": "Processing",
}
