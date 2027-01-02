"""Synthetic reviewed module shapes; run with scripts/test_studio_ai_no_db.py."""
import copy
import json
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from learner_api.risk_studio import CATALOGUE, RISK_MODULES
from learner_api.weekly_presentation import STAKEHOLDER_MODULES, studio_fields
from . import context, intelligence, views
from .navigation import destination
from .recommendations import recommend
from .routing import prepare
from .tools import AuthorizedTools
from .tests import account


def activity(cid, kind='reading', **extra):
    return dict(id=cid, title=cid, type=kind, isQuiz=kind == 'quiz', status='not-started',
                expectedHours=1, contentAvailable=True, **extra)


def fixture(module, learner_kind='commercial'):
    risk = module in RISK_MODULES
    def metadata(role):
        if risk:
            material, item = next((key, item) for key, item in CATALOGUE['weekly'].items()
                                  if item['role'] == role and item['teachingWeek'] == 1)
            settings = dict(masterstudyCourseId=CATALOGUE['courseId'], masterstudySectionId=item['sectionId'],
                            masterstudyMaterialId=int(material), teachingWeek=1)
        else:
            settings = dict(teachingWeek=1, parent_activity_id='M01-W01', source_content_type=role)
        return studio_fields(settings, role, module_id=module)
    section = next((key, item) for key, item in CATALOGUE['sections'].items()
                   if item['kind'] == 'point' and item['teachingWeek'] == 1)
    point_metadata = studio_fields(dict(masterstudyCourseId=CATALOGUE['courseId'],
        masterstudySectionId=int(section[0]), teachingWeek=1), 'Point material', module_id=module) if risk else {}
    rows = [activity('POSTER', **metadata('poster')),
            activity('GUIDE', studio={'navigationOnly': True}),
            {**activity('SUPPLEMENT', 'podcast', **metadata('podcast')), 'expectedHours': None},
            {**activity('QUIZ', 'quiz', **point_metadata), 'expectedHours': None},
            activity('VIDEO', 'video', **point_metadata), activity('READING', **point_metadata)]
    points = [] if risk else [dict(id='POINT', title='Verified teaching Point', componentIds=['QUIZ', 'VIDEO', 'READING'])]
    week = dict(id='delivery', moduleId=module, weekId='physical-week', slotNumber=3,
        weekNumber=3, kind='live-session', title='Selected learning week', progress=20,
        completedActivities=1, totalActivities=6)
    plan = dict(modules=[dict(id=module, title='Risk Management' if risk else 'Stakeholder Management')],
                selectedWeek=dict(weekId=week['id'], activities=rows))
    return context.project(learner_kind, plan, week, rows, points), (plan, week, rows, points)


class ReviewedModuleRecommendations(SimpleTestCase):
    def setUp(self):
        self.enterContext(patch('learner_api.studio_eligibility.require_studio_module', side_effect=lambda kind, pk, module_id=None, **kwargs: module_id))

    def test_risk_then_stakeholder_versions_use_verified_semantics_without_mutating_canonical_values(self):
        for module in [*sorted(RISK_MODULES), *sorted(STAKEHOLDER_MODULES)]:
            for kind in ('commercial', 'apprenticeship'):
                with self.subTest(module=module, learner=kind):
                    projected, raw = fixture(module, kind)
                    before, raw_before = copy.deepcopy(projected), copy.deepcopy(raw)
                    self.assertEqual(next(a for a in projected['activities'] if a['id'] == 'POSTER')['semanticRole'], 'poster')
                    self.assertNotIn('GUIDE', [a['id'] for a in projected['activities']])
                    row, reason = recommend(projected)
                    self.assertEqual(row['id'], 'VIDEO')
                    self.assertIn('required', reason)
                    self.assertIsNone(destination(projected, 'activity', 'POSTER'))
                    self.assertEqual(projected, before)
                    self.assertEqual(raw, raw_before)

    def test_learning_materials_precede_point_knowledge_check_in_both_modules(self):
        for module in (sorted(RISK_MODULES)[0], sorted(STAKEHOLDER_MODULES)[0]):
            projected, _ = fixture(module)
            for expected in ('VIDEO', 'READING', 'QUIZ'):
                row, reason = recommend(projected)
                self.assertEqual(row['id'], expected)
                row['status'] = 'completed'
            row, reason = recommend(projected)
            self.assertEqual(row['id'], 'SUPPLEMENT')
            self.assertIn('optional', reason)
            self.assertIn('supplementary', reason)

    def test_resume_in_progress_in_next_point_and_prefer_active_among_equal_candidates(self):
        for module in (sorted(RISK_MODULES)[0], sorted(STAKEHOLDER_MODULES)[0]):
            projected, _ = fixture(module)
            reading = next(a for a in projected['activities'] if a['id'] == 'READING')
            video = next(a for a in projected['activities'] if a['id'] == 'VIDEO')
            reading['status'] = 'in-progress'
            row, reason = recommend(projected)
            self.assertEqual(row['id'], 'READING'); self.assertIn('Continue', reason)
            video['status'] = 'in-progress'; projected['activeActivityId'] = 'READING'
            self.assertEqual(recommend(projected)[0]['id'], 'READING')
            projected['activeActivityId'] = 'POSTER'
            self.assertEqual(recommend(projected)[0]['id'], 'VIDEO')

    def test_unavailable_required_material_does_not_promote_its_quiz_or_optional_resources(self):
        for module in (sorted(RISK_MODULES)[0], sorted(STAKEHOLDER_MODULES)[0]):
            projected, _ = fixture(module)
            for row in projected['activities']:
                if row['id'] in ('VIDEO', 'READING'):
                    row['available'] = False
            chosen, reason = recommend(projected)
            self.assertIsNone(chosen)
            self.assertIn('Unfinished required', reason)
            self.assertIn('unavailable', reason)
            self.assertIsNone(destination(projected, 'activity', 'VIDEO'))

    def test_canonical_completed_week_is_not_reopened_for_a_poster_or_optional_activity(self):
        projected, _ = fixture(sorted(RISK_MODULES)[0])
        projected['_weekProgress'] = dict(progress=100, completedActivities=6, totalActivities=6)
        before = copy.deepcopy(projected)
        row, reason = recommend(projected)
        self.assertIsNone(row); self.assertIn('recorded as complete', reason)
        self.assertIn('certificate eligibility is checked separately', reason)
        self.assertEqual(projected, before)

    def test_endpoint_recommendation_is_deterministic_and_never_constructs_a_provider(self):
        for module in (sorted(RISK_MODULES)[0], sorted(STAKEHOLDER_MODULES)[0]):
            for kind in ('commercial', 'apprenticeship'):
                projected, _ = fixture(module, kind)
                selection = dict(moduleId=module, weekId=projected['weekId'])
                request = RequestFactory().post('/ai/', dict(selection=selection,
                    messages=[dict(role='user', content='What should I study next?')]), content_type='application/json')
                request._dont_enforce_csrf_checks = True
                actor = account(); actor.is_active = True
                with patch.object(views, 'authenticate_request', return_value=actor), \
                     patch.object(intelligence.canonical, 'require_profile', return_value=dict(id=70, learner_type=kind)), \
                     patch.object(intelligence, 'resolve', return_value=projected) as read, \
                     patch.object(views, 'configured_client', side_effect=AssertionError('Provider forbidden')) as provider:
                    answers = []
                    for _ in range(2):
                        views._rates.clear()
                        response = views.chat(request, kind, 7)
                        self.assertEqual(response.status_code, 200)
                        events = [json.loads(line) for line in b''.join(response.streaming_content).splitlines()]
                        self.assertEqual(events[-1]['metrics']['providerRequests'], 0)
                        self.assertEqual(events[-1]['metrics']['databaseQueries'], 0)
                        self.assertEqual(events[-1]['actions'][0]['componentId'], 'VIDEO')
                        self.assertEqual(events[-1]['actions'][0]['label'], 'Open Video')
                        self.assertIn('required', events[-1]['blocks'][-1]['note'])
                        answers.append((events[0]['text'], events[-1]['actions'], events[-1]['blocks']))
                    self.assertEqual(answers[0], answers[1]); provider.assert_not_called()
                    self.assertEqual(read.call_count, 2)


class RecommendationBoundaries(SimpleTestCase):
    def project(self, rows, points=None, active_id=None):
        week = dict(id='S', moduleId='OTHER', weekId='W', slotNumber=1, weekNumber=1,
                    kind='reading-week', title='Generic week')
        plan = dict(modules=[dict(id='OTHER', title='Generic module')], selectedWeek=dict(activities=rows))
        return context.project('commercial', plan, week, rows, points or [], active_id)

    def test_titles_do_not_classify_a_real_reading_as_a_poster(self):
        projected = self.project([activity('Weekly Poster')])
        self.assertEqual(recommend(projected)[0]['id'], 'Weekly Poster')
        self.assertEqual(destination(projected, 'activity', 'Weekly Poster')['label'], 'Open Reading Room')

    def test_all_poster_shapes_and_overview_are_never_reading_room_or_reading_companions(self):
        for extra in ({'studio': {'weeklyRole': 'poster'}}, {'studio': {'poster': {'url': '/assigned.pdf'}}},
                      {'sourceContentType': 'poster'}, {'studio': {'weeklyRole': 'chapter_overview'}}):
            projected = self.project([activity('P', **extra), activity('A', 'audio',
                sourceContentType='point_narrated', sourceReadingComponentIds=['P'])])
            self.assertIsNone(destination(projected, 'activity', 'P'))
            self.assertFalse(projected['activities'][1]['tutorConversation'])
            self.assertEqual(projected['activities'][1]['readingComponentIds'], [])

    def test_explicit_poster_request_opens_only_the_validated_week_overview(self):
        projected = self.project([activity('POSTER', studio={'weeklyRole': 'poster'})])
        tools = AuthorizedTools(account(), 'commercial', 7, projected)
        text = prepare(tools, [dict(role='user', content='Open POSTER')])
        self.assertIn('week overview', text)
        self.assertEqual(tools.actions, [dict(kind='week', componentId='W', moduleId='OTHER',
                                             weekId='reading:OTHER:1', label='Open selected week')])

    def test_point_destination_chooses_an_available_learning_member(self):
        projected = self.project([activity('POSTER', studio={'weeklyRole': 'poster'}),
                                 {**activity('UNAVAILABLE'), 'contentAvailable': False}, activity('READING')],
            [dict(id='POINT', title='Verified Point', componentIds=['POSTER', 'UNAVAILABLE', 'READING'])])
        self.assertEqual(destination(projected, 'point', 'POINT')['componentId'], 'READING')

    def test_correct_destinations_for_each_activity_presentation_and_quiz_precedence(self):
        for kind, label in [('reading', 'Open Reading Room'), ('video', 'Open Video'), ('audio', 'Open Audio'),
                            ('podcast', 'Open Audio'), ('powerpoint', 'Open Slides'), ('reflection', 'Open Reflection'), ('quiz', 'Open Quiz')]:
            projected = self.project([activity('physical-id', kind)])
            action = destination(projected, 'activity', 'physical-id')
            self.assertEqual(action['label'], label)
            self.assertEqual(action['componentId'], 'physical-id')
            self.assertEqual(action['weekId'], 'reading:OTHER:1')
        projected = self.project([{**activity('Q'), 'isQuiz': True}])
        self.assertEqual(destination(projected, 'activity', 'Q')['label'], 'Open Quiz')

    def test_verified_point_order_wins_over_row_order_and_later_continuation(self):
        projected = self.project([{**activity('LATER'), 'status': 'in-progress'}, activity('FIRST')],
            [dict(id='P1', title='First Point', componentIds=['FIRST']), dict(id='P2', title='Second Point', componentIds=['LATER'])], 'LATER')
        self.assertEqual(recommend(projected)[0]['id'], 'FIRST')
        projected['activities'][1]['status'] = 'completed'
        self.assertEqual(recommend(projected)[0]['id'], 'LATER')

    def test_point_category_order_matches_studio_without_sorting_titles_or_ids(self):
        rows = [activity('Q', 'quiz'), activity('R2'), activity('V', 'video'), activity('R1')]
        projected = self.project(rows, [dict(id='P', title='Verified', componentIds=[r['id'] for r in rows])])
        for expected in ('R2', 'R1', 'V', 'Q'):
            chosen, _ = recommend(projected)
            self.assertEqual(chosen['id'], expected); chosen['status'] = 'completed'

    def test_optional_continuation_cannot_displace_required_work(self):
        projected = self.project([{**activity('OPTIONAL'), 'status': 'in-progress', 'expectedHours': None}, activity('REQUIRED')], active_id='OPTIONAL')
        self.assertEqual(recommend(projected)[0]['id'], 'REQUIRED')

    def test_ambiguous_memberships_empty_weeks_and_missing_progress_fail_honestly(self):
        projected = self.project([activity('A')], [dict(id=pid, title=pid, componentIds=['A']) for pid in ('P1', 'P2')])
        self.assertIsNone(recommend(projected)[0]); self.assertIn('uniquely verified', recommend(projected)[1])
        for rows in ([], [activity('P', studio={'weeklyRole': 'poster'})], [{**activity('DONE'), 'status': 'completed'}]):
            projected = self.project(rows)
            self.assertIsNone(recommend(projected)[0])
            self.assertNotIn('recorded as complete', recommend(projected)[1])
        projected = self.project([{**activity('UNKNOWN'), 'status': 'unknown'}])
        self.assertIsNone(recommend(projected)[0])
