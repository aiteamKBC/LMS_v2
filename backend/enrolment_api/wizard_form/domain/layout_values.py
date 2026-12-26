"""The limits, field and column types, built-in step tables and identifier patterns of
the enrolment wizard layout, with the error a refused layout raises, the safe identifier
quoting and the custom-field index of a layout. Pure values, no database.
"""
import re


#: A layout is a few KB; this only stops a runaway payload.
MAX_LAYOUT_BYTES = 512 * 1024
MAX_STEPS = 40
MAX_ITEMS_PER_STEP = 200
MAX_OPTIONS = 200
MAX_TEXT_ANSWER = 10_000
FIELD_TYPES = {"text", "number", "upload", "dropdown"}
#: SQL type of each custom field's column.
COLUMN_TYPES = {"text": "text", "dropdown": "text", "number": "numeric", "upload": "jsonb"}
#: Built-in steps -> (their table, its one-row-per-learner unique index, whether
#: this module may create the table). The first six already exist (see
#: apply_enrolment_wizard_tables / apply_extended_ilr_table); the rest have no
#: per-learner table until a custom field is added to them.
BUILTIN_STEP_TABLES = {
    "personal-details": ("Wizard_Personal_Details", "wizard_personal_details_learner_uniq", False),
    "ilr-details": ("Wizard_Ilr_Learner_Details", "wizard_ilr_learner_details_learner_uniq", False),
    "ilr": ("Extended_ILR", "extended_ilr_learner_uniq", False),
    "cv-job": ("Wizard_Cv_Job", "wizard_cv_job_learner_uniq", False),
    "plr": ("Wizard_Plr", "wizard_plr_learner_uniq", False),
    "skills-radar": ("Wizard_Skills_Radar", "wizard_skills_radar_learner_uniq", False),
    "introduction": ("Wizard_Introduction", "wizard_introduction_learner_uniq", True),
    "before-you-begin": ("Wizard_Before_You_Begin", "wizard_before_you_begin_learner_uniq", True),
    "inclusion": ("Wizard_Inclusion", "wizard_inclusion_learner_uniq", True),
    "policies": ("Wizard_Policies", "wizard_policies_learner_uniq", True),
    "next-steps": ("Wizard_Next_Steps", "wizard_next_steps_learner_uniq", True),
}
BUILTIN_STEP_LABELS = {
    "introduction": "Welcome",
    "before-you-begin": "Before You Begin",
    "personal-details": "Personal Details",
    "ilr-details": "ILR",
    "ilr": "Extended ILR",
    "cv-job": "CV/Job Description",
    "plr": "Personal Learning Record",
    "skills-radar": "Skills Radar",
    "inclusion": "Inclusion",
    "policies": "Policies",
    "next-steps": "What Happens Now?",
}
# Identifier shapes. Every table and column name is checked against these
# immediately before it is formatted into SQL, wherever it came from.
TABLE_RE = re.compile(r"^(Extended_ILR|Wizard_[A-Za-z0-9_]{1,60})$")
COLUMN_RE = re.compile(r"^Custom_[a-z0-9_]{1,60}$")
INDEX_RE = re.compile(r"^[a-z0-9_]{1,63}$")
CUSTOM_KEY_RE = re.compile(r"^cf_[a-z0-9_]{1,50}$")
BUILTIN_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.]{0,79}$")
CUSTOM_STEP_RE = re.compile(r"^custom-[a-z0-9-]{1,50}$")
PATH_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*){0,5}$")
TEXT_KEY_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,120}$")
#: Edited wording (layout["texts"]): how many slots, and how long each may be.
#: The wording is rendered by the wizard as text, never as HTML.
MAX_TEXTS = 600
MAX_TEXT_LENGTH = 20_000


class LayoutError(ValueError):
    """A layout the server will not publish; the message is shown to the admin."""


def _q(name, pattern):
    """A double-quoted identifier, refused unless it has the expected shape."""
    if not isinstance(name, str) or not pattern.match(name):
        raise LayoutError(f"Refusing unsafe identifier {name!r}.")
    return f'"{name}"'


def _slug(text, limit=40):
    out = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return out[:limit].strip("_") or "field"


def custom_fields(layout):
    """Every custom field in the layout by key, with the slug of its step."""
    out = {}
    for step in (layout or {}).get("steps") or []:
        for item in step.get("items") or []:
            if isinstance(item, dict) and not item.get("builtin") and item.get("key"):
                out[item["key"]] = (item, step.get("slug"))
    return out
