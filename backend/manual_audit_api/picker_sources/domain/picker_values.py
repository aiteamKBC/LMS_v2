"""Picker value rules: catalogue type casing and date labels."""

# Catalog casing differs from the wire categories ('Reading+Quiz' vs 'reading+quiz').
_CATALOG_TYPES = {"video": "video", "reading+quiz": "Reading+Quiz", "audio": "audio"}


def _date_label(value):
    """ISO-ish display string for a date that may arrive as date or text."""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)
