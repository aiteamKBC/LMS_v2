"""Meeting artifacts as the user may see them, and stable snapshot JSON. Pure: no Django, DB or Graph."""

import json


def public_coach_meeting_artifact(artifact: dict) -> dict:
    public = {
        key: value
        for key, value in artifact.items()
        if key not in {
            "transcript_vtt",
            "transcript_text",
            "transcript_content_type",
            "transcript_fetched_at",
            "transcript_fetch_error",
        }
    }
    metadata = public.get("metadata")
    if isinstance(metadata, dict) and "_lms_booking_fingerprint" in metadata:
        public["metadata"] = {key: value for key, value in metadata.items()
                               if key != "_lms_booking_fingerprint"}
    return public


def coach_meeting_snapshot_json(value, fallback):
    return json.dumps(value if value is not None else fallback, default=str)
