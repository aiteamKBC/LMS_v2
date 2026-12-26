"""The training team's prompt documents and the end-point assessment plans, read from disk."""
import logging
from pathlib import Path

from coach_api.ai_feedback.domain.draft_values import (
    EPA_BY_NAME,
    EPA_BY_STANDARD,
    MAX_EPA_CHARS,
    _s,
)
from coach_api.ai_feedback.infrastructure.ksb_sources import _programme_standard

logger = logging.getLogger('coach_api.ai_marking')


#: The training team's prompt documents. Kept inside the backend package so
#: they ship in the backend image: the image is built from ``backend/`` alone,
#: so a file at the repository root never reached the deployed container and
#: every draft ran with no saved prompt.
PROMPT_DIR = Path(__file__).resolve().parents[2] / "prompts"
#: The assignment marking policy, maintained by the training team. Read from
#: disk, so a revision takes effect without a code change.
PROMPT_PATH = PROMPT_DIR / "AI_marking_prompt.MD"
#: The reflection-validation policy. A separate document because it is a
#: different job: an assignment is a work product assessed against the EPA plan
#: and the whole KSB framework, while a reflection is a short piece of writing
#: about one activity, judged mainly on whether it genuinely engages with that
#: activity. Running the assignment policy over a reflection produced a
#: thousand words of portfolio assessment about a fifteen-minute video.
REFLECTION_PROMPT_PATH = PROMPT_DIR / "AI_reflection_prompt.MD"
#: End-point assessment plans, one per apprenticeship standard. The prompt asks
#: for an EPA portfolio contribution rating and says to use the EPA name and
#: IFaTE standard only where actually provided, so supplying the right plan is
#: what lets that section be grounded rather than guessed.
EPA_DIR = Path(__file__).resolve().parents[2] / "EPA_files"


def load_epa_plan(programme_name, ksb_profile_name=""):
    """The end-point assessment plan for this learner's standard.

    Chosen by standard reference where the programme has one, and otherwise by
    a narrow name match. Deliberately narrow: citing the wrong EPA plan would
    ground the portfolio rating in criteria that do not apply, which is worse
    than the prompt's own fallback of omitting what was not provided.

    Returns ``(text, filename)`` -- the filename so the coach can be told which
    plan the rating was judged against.
    """
    standard = _programme_standard(programme_name)
    filename = EPA_BY_STANDARD.get(standard, "")

    if not filename:
        haystack = f"{_s(programme_name)} {_s(ksb_profile_name)}".lower()
        for needles, candidate in EPA_BY_NAME:
            if any(needle in haystack for needle in needles):
                filename = candidate
                break

    if not filename:
        return "", ""

    path = EPA_DIR / filename
    if not path.exists():
        logger.warning("EPA plan %s is referenced but missing from %s", filename, EPA_DIR)
        return "", ""

    try:
        import pypdf

        reader = pypdf.PdfReader(str(path))
        pages = [page.extract_text() or "" for page in reader.pages]
        text = "\n".join(page for page in pages if page.strip())
    except Exception:  # noqa: BLE001 - a missing plan degrades, never fails
        logger.warning("Could not read the EPA plan %s", filename, exc_info=True)
        return "", ""

    return text[:MAX_EPA_CHARS], filename


def load_prompt_document(path=None):
    """The marking policy as the training team wrote it.

    Read from disk on each call rather than cached at import, so an edit to
    AI_marking_prompt.MD takes effect on the next generation without a restart.
    The file is small and this runs once per coach click.
    """
    path = path or PROMPT_PATH
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        logger.error("Could not read the marking prompt at %s", path, exc_info=True)
        return ""
