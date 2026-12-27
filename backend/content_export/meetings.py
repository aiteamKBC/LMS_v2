"""Bounded, read-only delivery references. No attendance, participant or calendar writes."""

import hashlib
import json
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit, urlunsplit

from .contract import ExportError
from .selectors import source_connection

UNAVAILABLE = {"cancelled", "canceled", "deleted", "superseded", "failed"}


def meeting_url(value):
    """Preserve Teams' required context query, unlike a file's expired SAS query."""
    try:
        url = urlsplit(str(value or "").strip())
        if (
            url.scheme == "https"
            and url.hostname
            in {"teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft"}
            and not url.username
            and not url.password
            and url.port in (None, 443)
            and url.path.strip("/")
            and len(value) <= 8192
        ):
            return urlunsplit((url.scheme, url.netloc, url.path, url.query, ""))
    except (ValueError, TypeError):
        pass
    return ""


def join_reference(module_id, owner_id, series, occurrence, authored):
    """Match the LMS's explicit replacement/occurrence/series precedence."""
    source = [
        c
        for c in authored
        if c["module_catalogue_id"] == owner_id
        and c.get("type", "live_session") == "live_session"
    ]
    own = [
        c
        for c in authored
        if c["module_catalogue_id"] == module_id
        and c.get("type", "live_session") == "live_session"
    ]
    identity, number = (
        str(occurrence["id"]),
        str(occurrence.get("session_number") or ""),
    )
    exact = [
        i
        for i, c in enumerate(source)
        if c.get("occurrence_id") == identity
        or (
            c.get("series_id") == str(series["id"])
            and str(c.get("session_number") or "") == number
        )
    ]
    whole = [
        c
        for c in source
        if c.get("series_id") == str(series["id"])
        and not c.get("occurrence_id")
        and not c.get("session_number")
    ]
    candidates = (
        [own[i].get("link_override") for i in exact[:1] if i < len(own)]
        if module_id != owner_id
        else []
    )
    candidates += [source[i].get("link_override") for i in exact]
    candidates += [c.get("link_override") for c in whole]
    candidates += [occurrence.get("join_url"), series.get("join_url")]
    candidates += [
        source[i].get(k)
        for i in exact
        for k in ("teams_meeting_url", "live_session_url")
    ]
    return next(
        (url for candidate in candidates if (url := meeting_url(candidate))), ""
    )


def component_references(module_id, owner_id, series, occurrence, authored):
    def linked(row):
        return row.get("occurrence_id") == occurrence["id"] or (
            row.get("series_id") == series["id"]
            and (
                not row.get("session_number")
                or str(row["session_number"]) == str(occurrence["session_number"])
            )
        )

    result = {
        c["id"] for c in authored if c["module_catalogue_id"] == module_id and linked(c)
    }
    if owner_id != module_id:
        source = [
            c
            for c in authored
            if c["module_catalogue_id"] == owner_id and c["type"] == "live_session"
        ]
        own = [
            c
            for c in authored
            if c["module_catalogue_id"] == module_id and c["type"] == "live_session"
        ]
        result.update(
            own[i]["id"] for i, c in enumerate(source) if linked(c) and i < len(own)
        )
    return sorted(result)


def instant(value):
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value
    try:
        result = datetime.fromisoformat(str(value))
        return result.replace(tzinfo=UTC) if result.tzinfo is None else result
    except (ValueError, TypeError):
        return None


def artifact_state(row):
    metadata = metadata_for(row)
    if metadata.get("lmsHiddenFromLearners") is True:
        return "hidden"
    saved = metadata.get("lmsBunnyRecording")
    saved = saved if isinstance(saved, dict) else {}
    # Preserve the LMS cutover: old Azure bytes cannot stand in for an unready
    # post-cutover Bunny recording. No migration/upload is started by a read.
    start = instant(row.get("scheduled_start"))
    uses_bunny = bool(saved) or bool(
        start and start >= datetime(2026, 11, 5, tzinfo=UTC)
    )
    if uses_bunny:
        return (saved or {}).get("state") or "pending"
    return row.get("archive_status") or "pending"


def metadata_for(row):
    value = row.get("metadata")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    return value if isinstance(value, dict) else {}


def recording_identity(row):
    meta = metadata_for(row)
    key = [meta.get(k) for k in ("callId", "createdDateTime", "endDateTime")]
    key = key if all(key) else row["id"]
    return hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()


def recording_duration(row):
    start, end = instant(row.get("created_datetime")), instant(row.get("end_datetime"))
    seconds = int((end - start).total_seconds()) if start and end else 0
    return seconds if 0 < seconds <= 86400 else None


def load(conn, module_id):
    from .live import module_row

    module = module_row(conn, module_id)
    owner = module.get("teams_shared_source_module_id") or module_id
    if owner != module_id:
        module_row(conn, owner)
    sessions = list(
        conn.execute(
            """SELECT id,module_catalogue_id,start_datetime,timezone,
        duration_minutes,status,join_url FROM curriculum.live_sessions
        WHERE module_catalogue_id=%s ORDER BY start_datetime,id LIMIT 1001""",
            [owner],
        )
    )
    if len(sessions) > 1000:
        raise ExportError("schedule_budget_exceeded", 413)
    occurrences = (
        list(
            conn.execute(
                """SELECT id,live_session_id,session_number,scheduled_start,
        scheduled_end,status,join_url FROM curriculum.live_session_occurrences
        WHERE live_session_id=ANY(%s) ORDER BY scheduled_start,id LIMIT 10001""",
                [[row["id"] for row in sessions]],
            )
        )
        if sessions
        else []
    )
    if len(occurrences) > 10000:
        raise ExportError("schedule_budget_exceeded", 413)
    authored = list(
        conn.execute(
            """SELECT c.id,c.type,c.module_catalogue_id,
        c.settings_json->>'teamsOccurrenceId' AS occurrence_id,
        c.settings_json->>'teamsLiveSessionId' AS series_id,
        coalesce(nullif(c.settings_json->>'teamsSessionNumber',''),c.settings_json->>'recordingSessionNumber') AS session_number,
        c.settings_json->>'liveSessionLinkOverride' AS link_override,
        c.settings_json->>'teamsMeetingUrl' AS teams_meeting_url,
        c.settings_json->>'liveSessionUrl' AS live_session_url
        FROM curriculum.components c LEFT JOIN curriculum.weeks w
        ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
        WHERE c.module_catalogue_id=ANY(%s) AND c.type IN ('live_session','recording_placeholder')
        AND c.deleted_at IS NULL AND c.is_programme_deleted IS NOT TRUE
        AND (w.id IS NULL OR (w.deleted_at IS NULL AND w.is_programme_deleted IS NOT TRUE))
        ORDER BY w.display_order,w.week_number,w.id,c.display_order,c.id LIMIT 10001""",
            [[owner, module_id]],
        )
    )
    if len(authored) > 10000:
        raise ExportError("schedule_budget_exceeded", 413)
    recordings = (
        list(
            conn.execute(
                """SELECT a.id,a.occurrence_id,a.artifact_type,a.metadata,
        a.created_datetime,a.end_datetime,o.scheduled_start,r.status AS archive_status,r.container,r.blob_name
        FROM curriculum.live_session_artifacts a JOIN curriculum.live_session_occurrences o ON o.id=a.occurrence_id
        LEFT JOIN curriculum.session_result_archive r ON r.artifact_id=a.id AND r.occurrence_id=o.id
        WHERE o.live_session_id=ANY(%s) AND a.artifact_type='recording'
        ORDER BY o.scheduled_start,a.created_datetime,a.id LIMIT 10001""",
                [[row["id"] for row in sessions]],
            )
        )
        if sessions
        else []
    )
    if len(recordings) > 10000:
        raise ExportError("schedule_budget_exceeded", 413)
    return module, owner, sessions, occurrences, authored, recordings


def delivery(config, module_id):
    from .live import _json, allowed, envelope

    allowed(config, module_id)
    with source_connection() as conn:
        module, owner, series, occurrences, authored, recordings = load(conn, module_id)
    by_series = {s["id"]: s for s in series}
    result = []
    for occurrence in occurrences:
        session = by_series[occurrence["live_session_id"]]
        valid = (
            str(session["status"]).lower() not in UNAVAILABLE
            and str(occurrence["status"]).lower() not in UNAVAILABLE
        )
        assets = []
        for row in recordings:
            if (
                row["occurrence_id"] != occurrence["id"]
                or artifact_state(row) == "hidden"
            ):
                continue
            assets.append(
                {
                    "id": row["id"],
                    "state": artifact_state(row),
                    "media_identity": recording_identity(row),
                    "duration_seconds": recording_duration(row),
                    "created_at": row["created_datetime"],
                    "ended_at": row["end_datetime"],
                }
            )
        result.append(
            {
                "id": occurrence["id"],
                "series_id": session["id"],
                "session_number": occurrence["session_number"],
                "start_at": occurrence["scheduled_start"],
                "end_at": occurrence["scheduled_end"],
                "timezone": session["timezone"],
                "status": occurrence["status"] if valid else "cancelled",
                "component_ids": component_references(
                    module_id, owner, session, occurrence, authored
                ),
                "join_url": join_reference(
                    module_id, owner, session, occurrence, authored
                )
                if valid
                else "",
                "recordings": assets,
            }
        )
    return envelope(
        config,
        module_id,
        _json(
            {
                "module": {
                    k: module[k]
                    for k in (
                        "id",
                        "title",
                        "group_id",
                        "cohort_id",
                        "start_date",
                        "end_date",
                    )
                },
                "schedule_module_id": owner,
                "occurrences": result,
                "recording_completion": {"slack_seconds": 10, "slack_ratio": 0.02},
            }
        ),
    )


def media(config, module_id, occurrence_id, artifact_id):
    from .live import allowed, envelope

    allowed(config, module_id)
    with source_connection() as conn:
        _, _, series, occurrences, _, recordings = load(conn, module_id)
    occurrence = next((o for o in occurrences if o["id"] == occurrence_id), None)
    session = next(
        (s for s in series if occurrence and s["id"] == occurrence["live_session_id"]),
        None,
    )
    if (
        not occurrence
        or not session
        or str(session["status"]).lower() in UNAVAILABLE
        or str(occurrence["status"]).lower() in UNAVAILABLE
    ):
        raise ExportError("session_unavailable", 404)
    row = next(
        (
            r
            for r in recordings
            if r["id"] == artifact_id and r["occurrence_id"] == occurrence_id
        ),
        None,
    )
    if not row or artifact_state(row) == "hidden":
        raise ExportError("recording_unavailable", 404)
    if artifact_state(row) != "ready":
        raise ExportError("recording_processing", 409)
    saved = metadata_for(row).get("lmsBunnyRecording")
    saved = saved if isinstance(saved, dict) else {}
    if saved:
        import re

        from curriculum_api.bunny_stream import library_secret

        library, video = (
            str(saved.get("libraryId") or ""),
            str(saved.get("videoId") or ""),
        )
        if not library.isdigit() or not re.fullmatch(r"[0-9a-fA-F-]{36}", video):
            raise ExportError("recording_unavailable", 503)
        key = library_secret(library, "TOKEN_KEY")
        if not key:
            raise ExportError("recording_unavailable", 503)
        expires = int(time.time()) + 300
        token = hashlib.sha256(f"{key}{video}{expires}".encode()).hexdigest()
        uri = f"https://iframe.mediadelivery.net/embed/{library}/{video}?" + urlencode(
            {"token": token, "expires": expires, "autoplay": "false"}
        )
        value = {
            "url": uri,
            "kind": "bunny_embed",
            "expires_at": datetime.fromtimestamp(expires, UTC).isoformat(),
        }
    else:
        from learner_api.evidence_storage import get_read_sas

        if not row.get("container") or not row.get("blob_name"):
            raise ExportError("recording_unavailable", 503)
        try:
            uri = get_read_sas(
                row["container"],
                row["blob_name"],
                ttl_minutes=5,
                content_type="video/mp4",
                content_disposition="inline",
            )
        except Exception:  # noqa: BLE001 — normalise storage-provider failures without exposing signed URLs.
            raise ExportError("recording_unavailable", 503) from None
        value = {
            "url": uri,
            "kind": "video",
            "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
        }
    return envelope(
        config,
        module_id,
        {"occurrence_id": occurrence_id, "artifact_id": artifact_id, **value},
    )
