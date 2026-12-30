"""Recording archive configuration: the private containers for recordings (by meeting type)
and transcripts, whether Azure Blob archiving is configured at all, and the archive
logger.
"""
import logging

from django.conf import settings
from learner_api.evidence_storage import azure_configured


logger = logging.getLogger("coach_api.recording_archive")


def recordings_container(meeting_type: str = "") -> str:
    """The container one meeting type's recordings belong in.

    Separate containers let retention, access review and deletion be set per
    kind of meeting in Azure -- a wellbeing support call should not share a
    governance policy with a taught class. Unknown types fall back to the
    general container rather than failing the archive.
    """
    mapping = getattr(settings, "AZURE_RECORDING_CONTAINERS_BY_TYPE", {}) or {}
    key = str(meeting_type or "").strip().lower()
    return mapping.get(key) or settings.AZURE_MEETING_RECORDINGS_CONTAINER


def archive_configured() -> bool:
    """True when blob archiving can run at all.

    Callers use this to leave Graph as the only source rather than failing: a
    deployment without storage credentials keeps working exactly as before.
    """
    return bool(azure_configured() and recordings_container())


def transcripts_container() -> str:
    return settings.AZURE_TRANSCRIPTS_CONTAINER
