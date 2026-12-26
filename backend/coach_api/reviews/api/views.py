"""Review instance HTTP endpoints.

The endpoints now live in modules beside this one: ``review_reconciliation_views``
(Aptem reconciliation preview, Outlook reservation check), ``learner_addition_views``
(learner-specific Review templates and creation), ``review_event_views`` (Review
slots, open the form from a calendar event) and ``instance_history_views`` (previous
occurrence, AI meeting summary, automatic Teams session). This module only re-exports
them, so ``coach_api.views`` and the previous-review PDF keep importing from here
unchanged. Patches still go through ``coach_api.views``, whose forwarding
(``views_compat``) reaches every coach layer module.
"""

from coach_api.reviews.api.review_reconciliation_views import (  # noqa: F401 - compatibility exports
    coach_aptem_review_reconciliation_preview,
    coach_review_outlook_reconcile,
)
from coach_api.reviews.api.learner_addition_views import (  # noqa: F401 - compatibility exports
    coach_review_learner_addition_templates,
    coach_review_learner_additions_create,
)
from coach_api.reviews.api.review_event_views import (  # noqa: F401 - compatibility exports
    coach_review_availability,
    coach_review_instance_for_event,
)
from coach_api.reviews.api.instance_history_views import (  # noqa: F401 - compatibility exports
    coach_automatic_review_session,
    coach_review_instance_meeting_summary,
    coach_review_instance_previous,
)
