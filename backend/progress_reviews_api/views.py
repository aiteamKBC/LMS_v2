"""HTTP endpoints for Progress Review PPTX generation.

    GET  /progress_reviews_api/learners/active
    GET  /progress_reviews_api/<int:learner_id>/periods
    GET  /progress_reviews_api/<int:learner_id>/pack?review_date=YYYY-MM-DD
    POST /progress_reviews_api/<int:learner_id>/generate
    POST /progress_reviews_api/<str:review_id>/publish
    GET  /progress_reviews_api/<str:review_id>/download
    GET  /progress_reviews_api/<str:review_id>/preview   (the deck as a PDF, for the in-page viewer)
    POST /progress_reviews_api/bulk-generate
    GET  /progress_reviews_api/<int:learner_id>/mcm/pack?meeting_date=YYYY-MM-DD
    GET  /progress_reviews_api/<int:learner_id>/mcm/runs/latest?meeting_date=YYYY-MM-DD
    POST /progress_reviews_api/<int:learner_id>/mcm/generate

Generated and uploaded decks are stored as owner-only drafts. The owner must
publish a draft before it becomes the learner-visible completed deck.

The mcm/* endpoints produce the Monthly Coaching Meeting deck through the same
pipeline (see mcm.py for how it differs from a Progress Review); its runs are
downloaded through the same /<review_id>/download endpoint.

This is a coach/admin workspace tool: generate/bulk-generate/download are
staff-only (login.permissions.staff_only), the same boundary the rest of the
console already draws. Preview (periods/pack) additionally admits the learner
themselves, matching how the existing calendar review endpoints are scoped
(learner_self_or_staff), so a learner can see their own upcoming review.

The code lives in ``progress_reviews_api/review_decks/{domain,application,infrastructure,api}/``;
this module is the compatibility facade that ``urls.py`` and tests import and
``mock.patch`` (writes are forwarded, see ``review_decks/facade_forwarding.py``).
"""
import io  # noqa: F401 - views stays the patch point
import json  # noqa: F401 - views stays the patch point
import logging
from datetime import date, datetime  # noqa: F401 - views stays the patch point

from django.conf import settings  # noqa: F401 - views stays the patch point
from django.http import HttpResponse, JsonResponse  # noqa: F401 - views stays the patch point
from django.views.decorators.csrf import csrf_exempt  # noqa: F401 - views stays the patch point

from login.permissions import (  # noqa: F401 - views stays the patch point
    auth_gate_enabled,
    authenticate_request,
    staff_only,
)

from . import edits, mcm, pdf_preview, runs, storage  # noqa: F401 - views stays the patch point
from .evidence_images import default_image_fetcher  # noqa: F401 - views stays the patch point
from .identity import LearnerIdentityError, identity_for_run, identity_from_enrolment_id  # noqa: F401 - views stays the patch point
from .period import ReviewPeriod, iter_review_periods, resolve_review_period  # noqa: F401 - views stays the patch point
from .permissions import canonical_learner_self_only, canonical_learner_self_or_staff  # noqa: F401 - views stays the patch point
from .pptx_generator import generate_progress_review_pptx  # noqa: F401 - views stays the patch point
from .review_pack import _parse_date, build_review_pack  # noqa: F401 - views stays the patch point
from progress_reviews_api.review_decks.domain.deck_rules import (  # noqa: F401 - views stays the patch point
    GenerationError,
    MAX_EDIT_IMAGE_BYTES,
    MAX_UPLOADED_PPTX_BYTES,
    STAFF_ROLES,
    _deck_label,
    _image_content_type,
    _is_staff,
    _period_of,
    _programme_window,
    _slugify,
)
from progress_reviews_api.review_decks.infrastructure.learner_sources import (  # noqa: F401 - views stays the patch point
    _account_profile_id,
    _boundary_identity,
    _curriculum_programme_id,
)
from progress_reviews_api.review_decks.infrastructure.upload_files import (  # noqa: F401 - views stays the patch point
    _is_pptx,
    _normalised_jpeg,
)
from progress_reviews_api.review_decks.application.deck_generation import (  # noqa: F401 - views stays the patch point
    _generate_for_learner,
    _new_revision,
    _render_deck,
    _result_for_run,
    _store_deck,
)
from progress_reviews_api.review_decks.api.request_values import (  # noqa: F401 - views stays the patch point
    _current_email,
    _error,
    _json_body,
    _meeting_date,
    _parse_date_param,
    _uploaded_pptx,
)
from progress_reviews_api.review_decks.api.deck_access import (  # noqa: F401 - views stays the patch point
    _authorised_pptx_file,
    _editable_run,
    _readable_run,
)
from progress_reviews_api.review_decks.api.review_views import (  # noqa: F401 - views stays the patch point
    active_learners,
    bulk_generate,
    generate,
    latest_run,
    pack,
    periods,
)
from progress_reviews_api.review_decks.api.file_views import (  # noqa: F401 - views stays the patch point
    download,
    preview,
)
from progress_reviews_api.review_decks.api.mcm_views import (  # noqa: F401 - views stays the patch point
    mcm_generate,
    mcm_latest_run,
    mcm_pack,
)
from progress_reviews_api.review_decks.api.revision_views import (  # noqa: F401 - views stays the patch point
    _upload_own,
    edit,
    edit_image,
    mcm_upload_own,
    publish,
    upload_own,
    upload_revision,
)

logger = logging.getLogger(__name__)


from .review_decks.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("review_decks",))
