"""The embedded KBC crest attachment, read once per process.

Moved from login/email_azure.py unchanged.
"""
import logging
from functools import lru_cache
from pathlib import Path

from login.transactional_mail.domain.message_layout import BRAND_LOGO_CID

logger = logging.getLogger('login.email')


#: ``login/assets``: this file sits two packages below ``login``.
_BRAND_LOGO_PATH = Path(__file__).resolve().parents[2] / "assets" / "report_logo_kent.png"


@lru_cache(maxsize=1)
def _brand_logo_bytes():
    """Read the logo once per process and let mail fall back to its alt text."""
    try:
        return _BRAND_LOGO_PATH.read_bytes()
    except OSError:
        logger.warning(
            "Brand logo missing at %s -- mail will fall back to its alt text.",
            _BRAND_LOGO_PATH,
        )
        return b""


def brand_logo_attachment():
    """Return the embedded KBC logo, or None when the asset is unavailable."""
    raw = _brand_logo_bytes()
    if not raw:
        return None
    return {
        "name": "kent-business-college.png",
        "content_type": "image/png",
        "content": raw,
        "content_id": BRAND_LOGO_CID,
    }
