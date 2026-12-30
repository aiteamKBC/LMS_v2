"""The learner's evidence as one bounded text block for the model."""
from coach_api.ai_feedback.domain.draft_values import MAX_EVIDENCE_CHARS, _s


def build_evidence_text(submission, files):
    """Everything the learner submitted, as one block of labelled prose.

    Labelled rather than raw JSON so the model reads it as a person's
    submission and can quote it back, which the prompt requires it to do.
    """
    sections = []

    def add(label, value):
        text = _s(value)
        if text:
            sections.append(f"{label}\n{text}")

    add("Activity", submission.get("activityTitle"))
    add("Activity type", submission.get("activityType"))
    add("Module", submission.get("module"))
    add("Week", submission.get("week"))
    add("Learning reflection", submission.get("learningReflection"))

    application_type = _s(submission.get("applicationType"))
    application_text = _s(submission.get("applicationText"))
    if application_type or application_text:
        add("Workplace application", f"{application_type}\n{application_text}".strip())

    benefits = submission.get("selectedBenefits") or []
    if benefits:
        add("Employer benefits selected", ", ".join(_s(b) for b in benefits if _s(b)))
    add("Employer benefit explanation", submission.get("benefitExplanation"))

    explanations = submission.get("ksbExplanations") or {}
    if isinstance(explanations, dict) and explanations:
        lines = [f"{code}: {_s(text)}" for code, text in explanations.items() if _s(text)]
        if lines:
            add("KSBs the learner suggested, with their explanations", "\n".join(lines))

    claimed = _s(submission.get("actualTimeHours"))
    planned = _s(submission.get("plannedOtjh"))
    if claimed or planned:
        add("Claimed learning time", f"Learner claimed {claimed or 'not stated'}; planned {planned or 'not stated'}")

    file_text = build_uploaded_evidence_text(files)
    if file_text:
        sections.append(file_text)

    return "\n\n".join(sections)[:MAX_EVIDENCE_CHARS]


def build_uploaded_evidence_text(files):
    """Label attachments identically for assignment and reflection feedback."""
    sections = []
    for entry in files:
        name = _s(entry.get("filename")) or "Unnamed file"
        text = _s(entry.get("text"))
        if text:
            sections.append(f"Uploaded evidence file: {name}\n{text}")
        else:
            # Named but not read: the model must know a file exists without
            # being free to describe contents it was never given.
            sections.append(
                f"Uploaded evidence file: {name}\n"
                f"(This file was submitted but its contents could not be read as text. "
                f"Do not describe or assess its contents.)"
            )

    return "\n\n".join(sections)[:MAX_EVIDENCE_CHARS]
