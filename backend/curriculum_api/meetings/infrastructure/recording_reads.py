"""Recording read sharing and identity, used by the recording views, the register and engagement."""
import threading
from contextlib import contextmanager

from ...meetings.domain.session_media_policy import artifact_metadata


# A few unseen seconds still count as the whole recording: the last 10 seconds,
# or 2% of a longer recording (about two and a half minutes of a two-hour lecture).
FULL_WATCH_SLACK_SECONDS = 10


FULL_WATCH_SLACK_RATIO = 0.02


_SHARED_RECORDINGS = threading.local()


@contextmanager
def shared_recording_reads():
    """Read each occurrence's recordings once while this block runs.

    A register checks many learners, one call each, and learners of one group
    share their sessions: the same recording rows were read once per learner.
    Only the recordings are shared; each learner's watch progress is still read
    for that learner. Outside the block every call reads afresh.
    """
    previous = getattr(_SHARED_RECORDINGS, 'rows', None)
    _SHARED_RECORDINGS.rows = {} if previous is None else previous
    try:
        yield
    finally:
        _SHARED_RECORDINGS.rows = previous


def _recording_identity(row):
    """The same Teams call and recording window identify one recording across duplicate ids."""
    meta = artifact_metadata(row)
    key = (meta.get('callId'), meta.get('createdDateTime'), meta.get('endDateTime'))
    return key if all(key) else row['id']
