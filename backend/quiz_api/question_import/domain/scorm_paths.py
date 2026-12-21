"""Safe, normalised member paths inside a SCORM zip; no I/O.

Moved from quiz_api/views.py unchanged.
"""
from posixpath import normpath
from urllib.parse import urlsplit


def _normalise_scorm_zip_path(member_name):
    cleaned = normpath(urlsplit(str(member_name).replace("\\", "/")).path).lstrip("/")
    if not cleaned or cleaned == "." or cleaned.startswith("../"):
        return ""
    return cleaned
