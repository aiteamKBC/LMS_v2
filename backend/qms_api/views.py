"""Deep Dive (QMS) endpoints: compatibility facade.

The code lives in ``qms_api/deep_dive/{domain,application,infrastructure,api}/``.
This module re-exports every moved name so ``qms_api.urls`` and tests that
``mock.patch("qms_api.views.<name>")`` keep working unchanged; writes to those
names are forwarded to the layer modules (see ``deep_dive/facade_forwarding.py``).
"""
from collections import Counter, defaultdict  # noqa: F401 - views stays the patch point
import json  # noqa: F401 - views stays the patch point
import re  # noqa: F401 - views stays the patch point

from django.db import DatabaseError, IntegrityError, connections, transaction  # noqa: F401 - views stays the patch point
from django.http import JsonResponse  # noqa: F401 - views stays the patch point
from django.utils import timezone  # noqa: F401 - views stays the patch point
from django.views.decorators.csrf import csrf_exempt  # noqa: F401 - views stays the patch point

from login.permissions import staff_only  # noqa: F401 - views stays the patch point

from .models import DeepDiveRecord, DeepDiveSyncRun  # noqa: F401 - views stays the patch point

from qms_api.deep_dive.domain.record_fields import (  # noqa: F401 - views stays the patch point
    EDITABLE_FIELDS,
    FIELD_MAP,
    OPERATIONAL_GROUP_FIELDS,
    _bil_overrides,
    _merged_operational,
    _metric_text,
    _normal,
    _operational_overrides,
    _raw_text,
    _text,
)
from qms_api.deep_dive.domain.review_calendar import (  # noqa: F401 - views stays the patch point
    _merge_review_calendar,
)
from qms_api.deep_dive.domain.record_payload import (  # noqa: F401 - views stays the patch point
    _serialize,
)
from qms_api.deep_dive.domain.monthly_batch import (  # noqa: F401 - views stays the patch point
    _created_user_values,
    _monthly_sync_selection,
    _postcode_area,
    _postcode_ordered_candidates,
)
from qms_api.deep_dive.infrastructure.ilr_reads import (  # noqa: F401 - views stays the patch point
    _ilr_contact,
    _ilr_postcodes_for_learners,
)
from qms_api.deep_dive.infrastructure.learner_context import (  # noqa: F401 - views stays the patch point
    _lms_context,
    _lms_summary_context,
    _reviewer_names,
)
from qms_api.deep_dive.infrastructure.learner_matching import (  # noqa: F401 - views stays the patch point
    _deep_dive_name_key,
    _directory_rows_for_records,
    _lms_matches,
)
from qms_api.deep_dive.application.monthly_sync import (  # noqa: F401 - views stays the patch point
    _sync_created_users,
)
from qms_api.deep_dive.api.request_values import (  # noqa: F401 - views stays the patch point
    _actor,
    _body,
)
from qms_api.deep_dive.api.record_views import (  # noqa: F401 - views stays the patch point
    deep_dive_ilr_contact,
    deep_dive_record_detail,
    deep_dive_record_summaries,
    deep_dive_records,
)
from qms_api.deep_dive.api.import_views import (  # noqa: F401 - views stays the patch point
    deep_dive_import,
    deep_dive_sync,
)


from .deep_dive.facade_forwarding import forward_attribute_writes  # noqa: E402 - must run after every re-export

forward_attribute_writes(__name__, contexts=("deep_dive",))
