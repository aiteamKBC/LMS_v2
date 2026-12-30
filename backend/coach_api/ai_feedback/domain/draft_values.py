"""Limits and plain values for an AI feedback draft: size caps, readable file formats, EPA plan choices and submission kinds."""
import json
from pathlib import Path


#: A reflection draft is 90-130 words, which is ~200 tokens of prose. The
#: ceiling is well above that because this model spends completion tokens on
#: internal reasoning before emitting any text: at 400 the budget was consumed
#: before the answer began and the call returned empty. Brevity is the prompt's
#: job; this only stops a runaway.
MAX_REFLECTION_OUTPUT_TOKENS = 2_000
#: Evidence text is truncated before it reaches the model. Long enough for a
#: full portfolio assignment, short enough that one oversized upload cannot
#: blow the context window or the bill.
MAX_EVIDENCE_CHARS = 60_000
#: Per-file cap, so one large PDF cannot crowd out the learner's own writing.
MAX_FILE_CHARS = 20_000
#: The model is asked for 1000-1200 words of prose; this leaves headroom
#: without inviting an essay.
MAX_OUTPUT_TOKENS = 4_000
#: Ceiling on a coach-supplied marking prompt. The authored files are a few
#: thousand characters, so this is generous; it exists so a paste accident
#: cannot turn one click into an enormous request.
MAX_PROMPT_CHARS = 30_000
# A marking guide is sent only for the current draft; it is not retained as a
# learner evidence file.  Keep the upload bounded before parsing it so a coach
# cannot accidentally turn one click into an unbounded memory/model request.
MAX_PROMPT_FILE_BYTES = 5 * 1024 * 1024
#: Extensions we can read as text. Images are listed for the model as context
#: ("a screenshot was provided") but their content is not read.
TEXT_EXTRACTORS = {".pdf", ".docx", ".pptx", ".txt", ".md"}
TEXT_CONTENT_TYPES = {
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
    "text/plain": ".txt",
    "text/markdown": ".md",
}
#: Which plan governs which standard. Keyed on the standard reference because
#: that is what the KSB profile already records (ksb_profiles.standard_source_id
#: holds "st0845-v1-1"), so the link is data rather than a name match:
#:
#:   ST0845  project controls professional   -- also used for associate project
#:                                              manager, per the training team
#:   ST0596  marketing executive
#:   ST0612  marketing manager
EPA_BY_STANDARD = {
    "st0845": "PCP_EPA.pdf",
    "st0596": "ME_EPA.pdf",
    "st0612": "MM_EPA.pdf",
}
#: Fallback for programmes whose profile carries no standard reference, matched
#: against the programme or profile name. Deliberately narrow: a wrong EPA plan
#: is worse than none, because the rating would cite the wrong assessment.
EPA_BY_NAME = (
    (("project control", "pcp", "associate project manager", "apm"), "PCP_EPA.pdf"),
    (("marketing executive", "marketing exec"), "ME_EPA.pdf"),
    (("marketing manager",), "MM_EPA.pdf"),
)
#: The plans run to 65-91k characters. Sent whole rather than excerpted -- the
#: grading descriptors, portfolio requirements and KSB references are spread
#: throughout, so windowing would cut the rating loose from its criteria.
MAX_EPA_CHARS = 60_000


def _s(value):
    return str(value or "").strip()


def _evidence_file_format(content_type, filename):
    suffix = Path(filename or "").suffix.lower()
    if suffix in TEXT_EXTRACTORS:
        return suffix
    mime = _s(content_type).split(";", 1)[0].strip().lower()
    return TEXT_CONTENT_TYPES.get(mime, "")


def _decode_json(value):
    """curriculum JSONB columns are sometimes JSON strings holding JSON."""
    for _ in range(4):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    return value


def _is_assignment(submission):
    """Which marking policy applies. Decided server-side, from one list.

    An assignment is a work product assessed against the EPA plan; a reflection
    is a short piece of writing about one activity, and they have separate
    prompts because they are separate jobs. Keeping the test here rather than in
    the client stops the two from disagreeing about which prompt a submission is
    marked with.
    """
    from coach_api.marking.domain.activity_types import ASSIGNMENT_ACTIVITY_TYPES

    return _s(submission.get("activityType")).lower() in ASSIGNMENT_ACTIVITY_TYPES
