"""Transcript evidence rules for Check Session: the transcript basis compared across a run,
and whether one identified call sits inside one ended meeting report.
"""

from coach_api.reviews.infrastructure.migrated_session_scope import instant, report_window


def _transcript_basis(artifacts):
    """Content is compared separately; recording changes cannot invalidate this basis."""
    result = []
    for row in artifacts:
        if row.get('artifact_type') != 'transcript':
            continue
        metadata = row.get('metadata') or {}
        start = instant(row.get('created_datetime') or metadata.get('createdDateTime'))
        end = instant(row.get('end_datetime') or metadata.get('endDateTime'))
        result.append((row.get('graph_artifact_id'), row.get('call_id') or metadata.get('callId'),
                       start.isoformat() if start else None, end.isoformat() if end else None))
    return sorted(result, key=lambda row: row[0])


def _single_call_ended(transcripts, reports, now):
    """Require one identified transcript call within one ended meeting report.

    Report IDs do not carry a documented call ID. This conservative envelope
    permits a single call without attributing a report to multiple calls.
    """
    calls = set()
    for row in transcripts:
        call = row.get('call_id') or (row.get('metadata') or {}).get('callId')
        if not isinstance(call, str) or not call.strip():
            return False
        calls.add(call)
    if not transcripts or len(calls) != 1 or len(reports) != 1:
        return False
    report_start, report_end = report_window(reports[0])
    if not report_start or not report_end or report_start >= report_end or report_end > now:
        return False
    for row in transcripts:
        metadata = row.get('metadata') or {}
        start = instant(row.get('created_datetime') or metadata.get('createdDateTime'))
        end = instant(row.get('end_datetime') or metadata.get('endDateTime'))
        if not start or not end or not report_start <= start < end <= report_end:
            return False
    return True
