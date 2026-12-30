"""AI-assisted first draft of coach feedback for a learner submission.

What this is
------------
A coach opens a submission in the marking queue and presses "Generate AI
feedback". This assembles the three inputs the marking policy calls for --
the learner's own evidence, the KSB framework their programme is assessed
against, and the marking prompt in AI_marking_prompt.MD -- sends them to the
configured OpenAI model, and returns a draft report for the coach to edit.

What this is not
----------------
It never marks anything. The output lands in the feedback textarea as text the
coach can rewrite or discard; no status changes, no KSBs are awarded, nothing
is written to the submission until the coach presses one of the decision
buttons themselves. That is the policy's own first non-negotiable -- human
oversight is mandatory -- and it is enforced here by the endpoint simply having
no write path, not by convention.

The three inputs
----------------
1. Evidence. The learner's written reflection, workplace application, employer
   benefit and declared time, plus the text of any approved evidence file they
   uploaded (PDF, DOCX and PPTX are read; images are named but not read, since this
   model call is text-only). Nothing is inferred beyond what they submitted.

2. KSB framework, scoped to the activity. Read from the component's own
   ksb_mappings -- the codes the curriculum author assigned to this specific
   activity -- and marked authoritative in the prompt, so the model may only
   map to those. The whole programme profile is deliberately not sent: offering
   71 codes for one reading task invites a mapping the activity was never
   designed to evidence, and a coach reading a plausible claim has no easy way
   to see that the activity does not carry that KSB at all.

3. The prompt. Loaded from coach_api/prompts/AI_marking_prompt.MD rather
   than pasted in here, because it is the document the training team edits.
   Keeping one copy means their next revision takes effect without a code
   change, and there is no second version to drift out of date.

4. The end-point assessment plan for the learner's apprenticeship standard,
   from EPA_files/. The prompt asks for an EPA portfolio contribution rating,
   which is only meaningful against the plan that actually governs the
   standard, so the right one is selected by standard reference (ST0845, ST0596
   or ST0612) rather than by guessing from the programme name.

The prompt file is written for an n8n workflow and carries {{ $('Webhook')... }}
placeholders. Those are substituted where this system has the equivalent value
and stripped where it does not, so the model never sees raw template syntax --
see _render_prompt.

The code now lives in ``coach_api/ai_feedback/{domain,application,infrastructure,api}/``;
this module re-exports every moved name and stays the import and patch point
(``coach_api.ai_marking`` is an alias of it).
"""
import json  # noqa: F401 - ai_marking.py stays the patch point
import logging  # noqa: F401 - ai_marking.py stays the patch point
import re  # noqa: F401 - ai_marking.py stays the patch point
from pathlib import Path  # noqa: F401 - ai_marking.py stays the patch point

from django.conf import settings  # noqa: F401 - ai_marking.py stays the patch point
from django.db import DatabaseError, connections  # noqa: F401 - ai_marking.py stays the patch point
from django.http import JsonResponse  # noqa: F401 - ai_marking.py stays the patch point
from django.views.decorators.csrf import csrf_exempt  # noqa: F401 - ai_marking.py stays the patch point
from django.views.decorators.http import require_POST  # noqa: F401 - ai_marking.py stays the patch point

from learner_api.ksb_sources import resolve_source  # noqa: F401 - ai_marking.py stays the patch point

from coach_api.shared.api.auth import authenticated_coach_email, coach_access_required, read_only_view  # noqa: F401 - ai_marking.py stays the patch point
from coach_api.ai_feedback.domain.draft_values import (  # noqa: F401 - ai_marking.py stays the patch point
    EPA_BY_NAME,
    EPA_BY_STANDARD,
    MAX_EPA_CHARS,
    MAX_EVIDENCE_CHARS,
    MAX_FILE_CHARS,
    MAX_OUTPUT_TOKENS,
    MAX_PROMPT_CHARS,
    MAX_PROMPT_FILE_BYTES,
    MAX_REFLECTION_OUTPUT_TOKENS,
    TEXT_CONTENT_TYPES,
    TEXT_EXTRACTORS,
    _decode_json,
    _evidence_file_format,
    _is_assignment,
    _s,
)
from coach_api.ai_feedback.domain.evidence_text import (  # noqa: F401 - ai_marking.py stays the patch point
    build_evidence_text,
    build_uploaded_evidence_text,
)
from coach_api.ai_feedback.domain.prompt_text import (  # noqa: F401 - ai_marking.py stays the patch point
    N8N_PLACEHOLDER,
    _render_prompt,
)
from coach_api.ai_feedback.infrastructure.evidence_files import (  # noqa: F401 - ai_marking.py stays the patch point
    collect_evidence_files,
    extract_file_text,
)
from coach_api.ai_feedback.infrastructure.ksb_sources import (  # noqa: F401 - ai_marking.py stays the patch point
    _programme_links,
    _programme_standard,
    load_component_ksbs,
    load_ksb_framework,
)
from coach_api.ai_feedback.infrastructure.policy_files import (  # noqa: F401 - ai_marking.py stays the patch point
    EPA_DIR,
    PROMPT_DIR,
    PROMPT_PATH,
    REFLECTION_PROMPT_PATH,
    load_epa_plan,
    load_prompt_document,
)
from coach_api.ai_feedback.infrastructure.learner_context import (  # noqa: F401 - ai_marking.py stays the patch point
    load_employer_context,
)
from coach_api.ai_feedback.infrastructure.openai_calls import (  # noqa: F401 - ai_marking.py stays the patch point
    _complete,
    _openai_client,
)
from coach_api.ai_feedback.application.feedback_drafts import (  # noqa: F401 - ai_marking.py stays the patch point
    _prompt_for,
    build_messages,
    extract_prompt_file,
    generate_marking_feedback,
    generate_monthly_feedback,
)
from coach_api.ai_feedback.api.submission_scope import (  # noqa: F401 - ai_marking.py stays the patch point
    _error,
    _load_scoped_submission,
)
from coach_api.ai_feedback.api.draft_views import (  # noqa: F401 - ai_marking.py stays the patch point
    coach_marking_ai_feedback,
    coach_marking_ai_prompt,
    marking_feedback_response,
    marking_prompt_response,
)

logger = logging.getLogger("coach_api.ai_marking")


from coach_api.ai_feedback.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("ai_feedback",))
