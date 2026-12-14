"""Meeting transcripts: reading Teams VTT and uploaded files into text and combining transcript parts. Pure: no Django, DB or Graph."""

from coach_api.shared.domain.values import clean_text
import re


COACH_MEETING_TRANSCRIPT_UPLOAD_MAX_BYTES = 5 * 1024 * 1024


# Teams writes each spoken line as ``<v Speaker Name>text</v>``. The optional
# ``.class`` suffixes belong to the tag, not to the name.
VTT_VOICE_SPAN_RE = re.compile(r"<v(?:\.[^\s>]+)*\s+([^>]*)>", re.IGNORECASE)


def coach_meeting_transcript_text(vtt_content: str) -> str:
    """Return a readable, speaker-attributed transcript body from WebVTT.

    A cue is ``[identifier] / timing / payload``, and only the payload is
    speech. Tracking that structure matters for a real Teams export:

    * Teams writes a GUID as the cue identifier. Treating it as speech (as
      dropping only all-digit lines did) filled the prompt with identifiers
      instead of conversation, which mattered because the prompt is capped.
    * The header block after ``WEBVTT`` (``Kind:``, ``Language:``) is not
      speech either, and sits outside every cue.

    Speaker names are kept: a recap built from an unattributed wall of text
    cannot tell what the coach committed to from what the learner did, so it
    attributes actions to the wrong person.
    """
    lines = []
    in_payload = False
    for raw_line in clean_text(vtt_content).splitlines():
        line = raw_line.strip()
        if not line:
            # A blank line closes the current cue; anything before the next
            # timing line is an identifier or a block we do not read.
            in_payload = False
            continue
        upper = line.upper()
        if upper.startswith("WEBVTT") or upper.startswith("NOTE"):
            in_payload = False
            continue
        if "-->" in line:
            in_payload = True
            continue
        if not in_payload:
            continue
        voice = VTT_VOICE_SPAN_RE.search(line)
        speaker = clean_text(voice.group(1)) if voice else ""
        text = re.sub(r"<[^>]+>", "", line).strip()
        if not text:
            continue
        lines.append(f"{speaker}: {text}" if speaker else text)
    return "\n".join(lines)


def uploaded_coach_meeting_transcript_text(upload) -> str:
    """Validate and extract a coach-supplied WebVTT summary source.

    Uploaded fallback transcripts are processed in memory. They are never
    stored as, or confused with, Microsoft Teams transcript artifacts.
    """
    filename = clean_text(getattr(upload, "name", ""))
    if not filename.lower().endswith(".vtt"):
        raise ValueError("Upload a WebVTT transcript with a .vtt file extension.")
    if int(getattr(upload, "size", 0) or 0) > COACH_MEETING_TRANSCRIPT_UPLOAD_MAX_BYTES:
        raise ValueError("The transcript is too large. Upload a .vtt file no larger than 5 MB.")

    content = upload.read(COACH_MEETING_TRANSCRIPT_UPLOAD_MAX_BYTES + 1)
    if not content or len(content) > COACH_MEETING_TRANSCRIPT_UPLOAD_MAX_BYTES:
        raise ValueError("The transcript is empty or larger than the 5 MB limit.")
    try:
        decoded = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("The .vtt transcript must use UTF-8 text encoding.") from exc
    if not decoded.lstrip().upper().startswith("WEBVTT"):
        raise ValueError("The uploaded file is not a valid WebVTT transcript.")

    transcript_text = coach_meeting_transcript_text(decoded)
    if not transcript_text:
        raise ValueError("The uploaded .vtt file does not contain any transcript text.")
    return transcript_text


def combine_coach_meeting_transcript_rows(rows: list[tuple[str, str]]) -> dict | None:
    """Combine all stored Teams transcript segments into one text source.

    Teams can split one meeting into multiple transcript artifacts when a
    recording is stopped and restarted. Keep the artifact IDs for traceability,
    but send the readable text to the summary as one chronological transcript.
    """

    artifact_ids: list[str] = []
    transcript_parts: list[str] = []
    for artifact_id, text in rows:
        artifact_id = clean_text(artifact_id)
        text = clean_text(text)
        if not text:
            continue
        if artifact_id:
            artifact_ids.append(artifact_id)
        transcript_parts.append(text)

    if not transcript_parts:
        return None
    return {
        "artifactId": ",".join(artifact_ids),
        "text": "\n\n".join(transcript_parts),
    }
