"""Planning writes exercise the real endpoint gates with isolated storage."""
from contextlib import nullcontext
from copy import deepcopy
from datetime import datetime, timezone
from inspect import unwrap
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase

from . import views, migrated_previous
from coach_api.reviews.infrastructure import previous_review_sources as previous_sources
from .migrated_review_planning import planning_response

TARGET = {'id': 'goal-1', 'focus': 'Action', 'evidence': 'Evidence', 'dueAt': '2026-12-10T09:00:00Z'}
OWNER = 'coach@example.invalid'


class ReviewPlanningEndpointTests(SimpleTestCase):
    def setUp(self):
        self.overlay = SimpleNamespace(
            event_key='imported-review:current', learner_profile_id=42, status='in-progress',
            updated_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
            template_snapshot={'templateSource': {'family': 'PR'}, 'sections': [{'key': 'actions', 'fields': [
                {'key': 'action', 'title': 'Agreed progress targets & actions from this review.', 'aptemType': 13},
            ]}]}, answers={'action': 'Old notes'}, meeting_intelligence={'summaryStatus': 'ready'}, save=Mock(),
        )
        self.definition = {'migratedForm': True, 'readOnly': False,
                           'template': {'reviewTypeCode': 'aptem_progress_review'}}
        self.previous = self.mock(migrated_previous, 'previous_review', return_value=JsonResponse({
            'available': True, 'instance': {'id': 'imported-review:previous'}, 'planningTargets': [TARGET],
        }))
        self.mock(views, '_imported_review_definition', return_value=self.definition)
        self.owned = self.mock(views, '_owned_migrated_overlay', return_value=self.overlay)
        self.mock(views.transaction, 'atomic', return_value=nullcontext())
        self.patch_path('coach_api.migrated_template_sync.synchronize_definition_locked', return_value=False)
        self.patch_path('coach_api.migrated_completion.complete_personal_support_if_ready')
        self.submit = self.patch_path('coach_api.migrated_completion.submit')
        self.mirror = self.patch_path('coach_api.migrated_completion_views._mirror_status')

    def mock(self, obj, name, **kwargs):
        patcher = patch.object(obj, name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def patch_path(self, path, **kwargs):
        patcher = patch(path, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def payload(self):
        return {'answers': {'action': 'Updated action'}, 'answerVersion': self.overlay.updated_at.isoformat(),
                'editedFields': ['action'], 'reviewPlanning': {'targets': [TARGET], 'previousOutcomes': {
                    'previousInstanceId': 'imported-review:previous', 'statuses': {'goal-1': 'partial'},
                }}}

    def request(self, payload, *, completing=False):
        request = RequestFactory().post('/synthetic/review', data=json.dumps(payload), content_type='application/json')
        request.coach_email = OWNER
        endpoint = views.coach_review_instance_complete if completing else views.coach_review_instance_answers
        return unwrap(endpoint)(request, self.overlay.event_key)

    def test_draft_saves_separate_planning_without_replacing_summary_state(self):
        response = self.request(self.payload())
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.overlay.answers, {'action': 'Updated action'})
        self.assertEqual(self.overlay.meeting_intelligence['summaryStatus'], 'ready')
        self.assertEqual(planning_response(self.overlay, 'PR')['targets'], [TARGET])
        self.assertEqual(planning_response(self.overlay, 'PR')['previousOutcomes'], {'goal-1': 'partial'})
        self.previous.assert_called_once_with(OWNER, self.overlay.event_key, profile_id=42)
        self.overlay.save.assert_called_once_with(update_fields=['answers', 'meeting_intelligence', 'updated_at'])

    def test_completion_requires_targets_and_stores_validated_outcomes(self):
        self.assertEqual(self.request(self.payload(), completing=True).status_code, 200)
        self.submit.assert_called_once_with(self.overlay, {'action': 'Updated action'})
        self.assertEqual(self.overlay.meeting_intelligence['reviewPlanning']['previous']['statuses'], {'goal-1': 'partial'})
        self.mirror.assert_called_once_with(self.overlay)

    def test_invalid_planning_does_not_write_answers_or_submit(self):
        for completing in (False, True):
            for change in ({'targets': [None]}, {'previousOutcomes': {'previousInstanceId': 'other', 'statuses': {}}}):
                with self.subTest(completing=completing, change=change):
                    payload = self.payload()
                    payload['reviewPlanning'].update(change)
                    before = deepcopy(self.overlay.meeting_intelligence)
                    self.assertEqual(self.request(payload, completing=completing).status_code, 400)
                    self.assertEqual(self.overlay.answers, {'action': 'Old notes'})
                    self.assertEqual(self.overlay.meeting_intelligence, before)
        self.overlay.save.assert_not_called()
        self.submit.assert_not_called()

    def test_draft_can_omit_planning_but_first_submission_requires_it(self):
        payload = self.payload()
        payload.pop('reviewPlanning')
        self.assertEqual(self.request(payload, completing=True).status_code, 400)
        self.assertEqual(self.request(payload).status_code, 200)
        self.assertNotIn('reviewPlanning', self.overlay.meeting_intelligence)
        self.previous.assert_not_called()

    def test_stale_version_and_terminal_statuses_never_write_planning(self):
        payload = self.payload()
        payload['answerVersion'] = 'stale'
        for completing in (False, True):
            self.assertEqual(self.request(payload, completing=completing).status_code, 409)
            for status in ('completed', 'awaiting-signature'):
                self.overlay.status = status
                self.assertEqual(self.request(self.payload(), completing=completing).status_code, 409)
            self.overlay.status = 'in-progress'
        self.previous.assert_not_called()
        self.overlay.save.assert_not_called()
        self.submit.assert_not_called()

    def test_unowned_review_is_rejected_before_target_reads(self):
        self.owned.return_value = None
        for completing in (False, True):
            self.assertEqual(self.request(self.payload(), completing=completing).status_code, 409)
        self.previous.assert_not_called()
        self.overlay.save.assert_not_called()

    def test_previous_read_failure_is_visible_and_cannot_save(self):
        self.previous.return_value = JsonResponse({'detail': 'Not available'}, status=404)
        response = self.request(self.payload())
        self.assertEqual(response.status_code, 400)
        self.assertIn('could not be verified', json.loads(response.content)['detail'])
        self.overlay.save.assert_not_called()

    def test_unrelated_review_family_rejects_planning(self):
        self.overlay.template_snapshot['templateSource']['family'] = 'PSP'
        self.assertEqual(self.request(self.payload()).status_code, 400)
        self.previous.assert_not_called()
        self.overlay.save.assert_not_called()


class PreviousPlanningReadTests(SimpleTestCase):
    def test_explicit_learner_lookup_is_owned_and_does_not_load_the_caseload(self):
        with patch.object(views.LearnerProfile.objects, 'annotate') as profiles, \
             patch.object(views, '_imported_review_definition', return_value=None), \
             patch.object(views, 'fetch_caseload_timetable_profiles') as caseload:
            profiles.return_value.filter.return_value.only.return_value = []
            response = migrated_previous.previous_review(OWNER, 'imported-review:current', profile_id=42)
        self.assertEqual(response.status_code, 404)
        profiles.return_value.filter.assert_called_once_with(id=42, coach_email_key=OWNER)
        caseload.assert_not_called()

    def test_radar_carry_forward_keeps_exact_family_while_planning_can_combine_prs(self):
        with patch.object(previous_sources, 'connections') as connections, \
             patch.object(views, 'get_learner_db_alias', return_value='enrolment'), \
             patch.object(previous_sources, '_sections_by_review', return_value={}):
            cursor = connections.__getitem__.return_value.cursor.return_value.__enter__.return_value
            cursor.description = []
            cursor.fetchall.return_value = []
            migrated_previous._sources(42, 'PR_SKILLS_RADAR')
            exact = cursor.execute.call_args.args[1][1]
            migrated_previous._sources(42, 'PR_SKILLS_RADAR', include_progress_family=True)
            combined = cursor.execute.call_args.args[1][1]
        self.assertIn('progress review (+ skills radar)', exact)
        self.assertNotIn('progress review', exact)
        self.assertIn('progress review', combined)
