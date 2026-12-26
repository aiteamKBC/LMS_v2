"""Review instance lifecycle HTTP endpoints.

The endpoints now live in modules beside this one: ``instance_start_views``
(initialize, local status, adopt booking), ``instance_booking_views`` (book),
``instance_form_views`` (detail, answers, progress, signature) and
``instance_status_views`` (complete, mark in progress by hand, reopen). This module
only re-exports them, so ``coach_api.views`` keeps importing from here unchanged.
Patches still go through ``coach_api.views``, whose forwarding (``views_compat``)
reaches every coach layer module.
"""

from coach_api.reviews.api.instance_start_views import (  # noqa: F401 - compatibility exports
    coach_review_instance_adopt_booking,
    coach_review_instance_initialize,
    coach_review_instance_local_status,
)
from coach_api.reviews.api.instance_booking_views import (  # noqa: F401 - compatibility exports
    coach_review_instance_book,
)
from coach_api.reviews.api.instance_form_views import (  # noqa: F401 - compatibility exports
    coach_review_instance_answers,
    coach_review_instance_detail,
    coach_review_instance_progress,
    coach_review_instance_signature,
)
from coach_api.reviews.api.instance_status_views import (  # noqa: F401 - compatibility exports
    coach_review_instance_complete,
    coach_review_instance_mark_in_progress_manually,
    coach_review_instance_reopen,
)
