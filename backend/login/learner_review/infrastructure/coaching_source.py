"""The external coaching source and the archived Aptem reviews behind the coaching tabs.

Moved from login/advanced_admin.py unchanged.
"""
import os
import sys
from collections import Counter, defaultdict

from django.conf import settings
from learner_api.models import EnrolmentUser
from login.learner_review.domain.review_values import _json_data, _review_day


def _coaching_connection_string():
    """The external coaching source is never opened by test/branch runners."""
    if ('test' in sys.argv or getattr(settings, 'RUN_APP_ON_TEST_BRANCH', False)
            or getattr(settings, 'USE_SECURITY_TEST_BRANCH', False)):
        return ''
    value = (os.environ.get('COACHING_SESSIONS_DATABASE_URL') or '').strip()
    if value.lower().startswith('psql '):
        value = value[5:].strip()
    return value.strip('"').strip("'").strip()


def _attach_archived_review_ids(groups, archive_rows, aptem_learner_id):
    """Link Aptem PDFs only for a unique learner/family/completed/planned day."""
    from learner_api.review_history import REVIEW_TYPES

    archived = defaultdict(list)
    for row in archive_rows:
        data = _json_data(row.get('review_data')) or {}
        if not isinstance(data, dict):
            continue
        learner_id = str(data.get('aptem_learner_id') or '').strip()
        if learner_id and learner_id != str(aptem_learner_id):
            continue
        family = 'mcm' if row['review_type'] in REVIEW_TYPES['monthly-coaching'] else 'pr'
        completed = _review_day(row.get('completed_date'))
        planned = _review_day(row.get('planned_scheduled_date'))
        aptem_review_id = str(row.get('aptem_review_id') or '').strip()
        if completed and aptem_review_id:
            archived[(family, completed, planned)].append(aptem_review_id)

    source_counts = Counter((family, row['completedDate'], row['plannedDate'])
                            for family in ('pr', 'mcm') for row in groups[family])
    for family in ('pr', 'mcm'):
        for row in groups[family]:
            key = (family, row['completedDate'], row['plannedDate'])
            if source_counts[key] == 1 and len(archived[key]) == 1:
                row['aptemReviewId'] = archived[key][0]


def _scoped_aptem_pdf(profile, aptem_review_id):
    from learner_api.aptem_review_pdf import imported_review_for_source, original_review_pdf
    from login.aptem_signed_reviews import read_synced_review_pdf

    source = EnrolmentUser.all_learners.get(pk=profile.enrolment_id)
    review = imported_review_for_source(source, aptem_review_id, kind='commercial')
    if review is None or (review.get('aptemLearnerId') and
                          review['aptemLearnerId'] != str(profile.aptem_id)):
        return None, None
    return review, read_synced_review_pdf(review) or original_review_pdf(review)
