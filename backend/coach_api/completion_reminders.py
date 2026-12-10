"""Containment for the retired Completion persistence subsystem.

The source reader and business policy remain available for a future approved
replacement, but this module performs no persistence, email dispatch or source
scan while the canonical storage design is undecided.
"""


def run(since, *, write=False, send=False, site_url="", now=None,
        source_reader=None, sender=None):
    del since, site_url, now, source_reader, sender
    return {
        "available": False,
        "reason": "completion_persistence_unavailable",
        "verified": 0,
        "unlinked": 0,
        "withheld": 0,
        "actionRequired": 0,
        "activeReminders": 0,
        "accepted": 0,
        "uncertain": 0,
        "dryRun": not write,
        "writeRequested": bool(write),
        "sendRequested": bool(send),
    }
