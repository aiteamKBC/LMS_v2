"""The Review Engine (review_instances.py): learner-anchored occurrence
resolution, eligibility, idempotent instances, answers, conditional fields
and completion. See tests_review_schedule.py for the programme-level
schedule preview this shares its table/date-maths with.
"""
import json
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.db import connection
from django.test import TestCase

from curriculum_api import views
import curriculum_api.review_management.api.commands as review_api_commands
import curriculum_api.review_management.application.instance_answers as review_application_instance_answers
import curriculum_api.review_management.application.instance_creation as review_application_instance_creation
import curriculum_api.review_management.application.instance_definitions as review_application_instance_definitions
import curriculum_api.review_management.application.instance_lifecycle as review_application_instance_lifecycle
import curriculum_api.review_management.application.instance_signatures as review_application_instance_signatures
import curriculum_api.review_management.application.learner_occurrences as review_application_learner_occurrences
import curriculum_api.review_management.domain.classification as review_domain_classification
import curriculum_api.review_management.domain.instance_rules as review_domain_instance_rules
import curriculum_api.review_management.infrastructure.instance_relations as review_infrastructure_instance_relations
import curriculum_api.review_management.infrastructure.instance_rows as review_infrastructure_instance_rows
import curriculum_api.review_management.infrastructure.instance_schema as review_infrastructure_instance_schema
import curriculum_api.review_management.infrastructure.relations as review_infrastructure_relations
import curriculum_api.review_management.infrastructure.schedule_schema as review_infrastructure_schedule_schema
import curriculum_api.review_management.infrastructure.template_rows as review_infrastructure_template_rows
import curriculum_api.review_management.infrastructure.template_schema as review_infrastructure_template_schema
import curriculum_api.review_management.infrastructure.type_rows as review_infrastructure_type_rows
import curriculum_api.review_management.infrastructure.type_schema as review_infrastructure_type_schema
from curriculum_api.review_management.domain.target_planning import TARGETS_KEY, OUTCOMES_KEY


class ReviewInstancesTestCase(TestCase):
    databases = {'default', 'enrolment'}

    def setUp(self):
        # Engine fixtures represent Native learners; identity lives outside
        # this suite's isolated Curriculum database. Exercise the real source
        # policy against explicit Native profiles without an enrolment DB.
        profiles = patch('learner_api.models.LearnerProfile.objects.only')
        query = profiles.start().return_value
        self.addCleanup(profiles.stop)
        query.filter.side_effect = lambda **filters: SimpleNamespace(
            first=lambda: SimpleNamespace(id=filters['pk'], enrolment_id=None, aptem_id=None),
        )
        views.reset_schema_ready_flags()
        views.invalidate_curriculum_cache()
        self._ensure_programmes_table()
        review_infrastructure_template_schema.provision_review_template_tables()
        review_infrastructure_type_schema.provision_review_types_table()
        review_infrastructure_schedule_schema.provision_review_schedule_tables()
        review_infrastructure_instance_schema.provision_review_instance_tables()
        self._clear()

    def _ensure_programmes_table(self):
        with connection.cursor() as cursor:
            if connection.vendor == 'postgresql':
                cursor.execute('create schema if not exists curriculum')
                table = 'curriculum.programmes'
            else:
                table = 'programmes'
            cursor.execute(
                f"""
                create table if not exists {table} (
                    id varchar(128) primary key,
                    programme_id varchar(128),
                    program_id varchar(128),
                    name varchar(255),
                    status varchar(32),
                    is_active boolean,
                    is_archived boolean,
                    created_at timestamp,
                    updated_at timestamp
                )
                """
            )

    def _clear(self):
        for table in (
            review_infrastructure_instance_relations.REVIEW_INSTANCE_SIGNATURES_TABLE,
            review_infrastructure_instance_relations.REVIEW_INSTANCE_ANSWERS_TABLE,
            review_infrastructure_instance_relations.REVIEW_INSTANCES_TABLE,
            review_infrastructure_relations.CLASH_RESOLUTIONS_TABLE,
            review_infrastructure_relations.OCCURRENCE_OVERRIDES_TABLE,
            review_infrastructure_relations.REVIEW_FIELDS_TABLE,
            review_infrastructure_relations.REVIEW_SECTIONS_TABLE,
            review_infrastructure_relations.REVIEW_TEMPLATES_TABLE,
            'programmes',
        ):
            with connection.cursor() as cursor:
                cursor.execute(f'delete from {views.authoring_table_name(table)}')
        # review_types is a seeded lookup table, not per-test data: re-seed it
        # rather than clearing it, since every Review needs a type.
        review_infrastructure_type_schema.seed_system_review_types()

    def _start(self, instance):
        """complete_review_instance now only accepts in-progress -> awaiting-
        signature/completed (Phase 3) -- this stands in for the real trigger
        (confirmed Teams attendance, see coach_api.views
        .apply_teams_attendance_status_transition) for tests that only care
        about field validation/completion, not the attendance transition
        itself."""
        review_infrastructure_instance_rows.force_review_instance_status_for_tests(instance['id'], review_domain_instance_rules.STATUS_IN_PROGRESS, actor='test')
        return review_infrastructure_instance_rows.get_review_instance(instance['id'])

    def _programme(self, programme_id='PROG-DATA', name='Data Technician'):
        views.insert_row('programmes', {
            'id': programme_id, 'programme_id': programme_id, 'program_id': programme_id,
            'name': name, 'status': 'active', 'is_active': True, 'is_archived': False,
            'created_at': views.datetime.utcnow(), 'updated_at': views.datetime.utcnow(),
        })
        views.invalidate_curriculum_cache()
        return programme_id

    def _create_review(self, programme_id, *, name, interval, unit, review_type_code=None, sections=None, **overrides):
        type_code = review_type_code or review_domain_classification.REVIEW_TYPE_CODE_MCM
        payload = {
            'name': name,
            'enabled': True,
            'reviewTypeId': review_infrastructure_type_rows.get_review_type_by_code(type_code)['id'],
            'recurrence': {'interval': interval, 'unit': unit},
            'scheduleAnchorDate': '2026-01-01',
            'applicableStatuses': [],
            'signatures': {'advisor': True, 'employer': False, 'participant': False, 'referrer': False},
            'visibleTo': {'advisor': True, 'employer': True, 'participant': True, 'referrer': True},
            'notifications': {'employer': False, 'participant': False},
            'sections': sections if sections is not None else [
                {'title': 'General', 'fields': [{'title': 'Notes', 'fieldType': 'text', 'required': True,
                 'configuration': {'semanticKey': 'meeting_summary'}}]},
            ],
        }
        payload.update(overrides)
        if sections is not None and type_code in ('mcm', 'progress_review'):
            # Active native templates require an explicit summary mapping on dev.
            # Keep the test's custom questions and their validation unchanged.
            payload['sections'] = [*payload['sections'], {
                'title': 'Meeting summary', 'fields': [{
                    'title': 'Summary', 'fieldType': 'text', 'required': False,
                    'configuration': {'semanticKey': 'meeting_summary'},
                }],
            }]
        review_id, errors = review_api_commands.create_review(programme_id, payload, actor='test')
        self.assertIsNone(errors, errors)
        return review_id

    def _template_row(self, review_id):
        return review_infrastructure_template_rows.get_review_template_row(review_id)

    # ---------------------------------------------------------------- A/B

    def test_aptem_identity_blocks_new_rows_and_preserves_saved_native_booking(self):
        from inspect import unwrap
        from django.test import RequestFactory
        from coach_api import views as coach_views
        from coach_api.models import CoachCalendarEvent
        from coach_api.review_sources import ReviewCreationBlocked
        from coach_api.test_review_source_separation import booking
        from learner_api.models import LearnerProfile, PlacementCoach

        owner = PlacementCoach.objects.using('default').create(
            id='review-engine-coach', name='Synthetic coach', email='coach@example.invalid', status='active',
        )
        LearnerProfile.objects.using('default').create(
            id=21, full_name='Synthetic learner', email='historic@example.invalid',
            lifecycle_status='active', learner_type='commercial', coach_id=owner.pk,
        )

        review_id = self._create_review('PROG-A', name='Monthly Coaching', interval=1, unit='months')
        template = self._template_row(review_id)
        args = dict(learner_id=21, learner_kind='', programme_id='PROG-A',
                    occurrence_number=1, target_date=date(2026, 11, 18))
        instance = review_application_instance_creation.ensure_review_instance(template, **args)
        record = booking('review:21:synthetic:1', review_instance_id=instance['id'], review_template_id=review_id,
                         owner_coach_id=owner.pk)
        # Keep the canonical owner on the booking's transaction/connection.
        record._meta.get_field('owner_coach').set_cached_value(record, owner)
        record.save(force_insert=True)
        before = CoachCalendarEvent.objects.filter(pk=record.pk).values().get()
        saved_instance = review_infrastructure_instance_rows.get_review_instance(instance['id'])

        with patch('learner_api.models.LearnerProfile.objects.only') as profiles:
            profiles.return_value.filter.return_value.first.return_value = SimpleNamespace(
                id=21, enrolment_id=None, aptem_id=9001,
            )
            with self.assertRaises(ReviewCreationBlocked):
                review_application_instance_creation.ensure_review_instance(template, **{**args, 'occurrence_number': 2})
            with self.assertRaises(ReviewCreationBlocked):
                review_application_instance_creation.create_learner_review_addition(
                    review_template_id=review_id, programme_id='PROG-A', learner_id=21,
                    target_date=date(2026, 12, 18),
                )
            self.assertEqual(review_application_instance_creation.ensure_review_instance(template, **args), saved_instance)
            with patch.object(coach_views, 'authenticated_coach_email', return_value=record.owner_email), \
                 patch.object(coach_views, 'find_generated_timetable_event', side_effect=AssertionError('Historical read regenerated a review')), \
                 patch.object(coach_views, 'synchronize_reserved_calendar_event', side_effect=AssertionError('Historical read contacted Graph')):
                response = unwrap(coach_views.coach_review_instance_for_event)(RequestFactory().post(
                    '/', data=json.dumps({'eventKey': record.event_key}), content_type='application/json',
                ))
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(response.content), {'instanceId': instance['id']})

        self.assertEqual(CoachCalendarEvent.objects.filter(pk=record.pk).values().get(), before)
        self.assertEqual(review_infrastructure_instance_rows.get_review_instance(instance['id']), saved_instance)
        with connection.cursor() as cursor:
            for table, expected in ((review_infrastructure_instance_relations.REVIEW_INSTANCES_TABLE, 1),
                                    (review_infrastructure_instance_relations.LEARNER_REVIEW_ADDITIONS_TABLE, 0)):
                cursor.execute(f'SELECT COUNT(*) FROM {views.authoring_table_name(table)} WHERE learner_id = %s', [21])
                self.assertEqual(cursor.fetchone()[0], expected)

    def test_monthly_review_occurrences_match_worked_example(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        template = self._template_row(review_id)
        occurrences = review_application_learner_occurrences.resolve_learner_occurrences(
            template, learner_id=1, learner_status=None,
            learner_start_date=date(2026, 8, 2),
            window_start=date(2026, 1, 1), window_end=date(2027, 1, 1),
        )
        dates = [o['targetDate'] for o in occurrences[:3]]
        self.assertEqual(dates, [date(2026, 9, 2), date(2026, 10, 2), date(2026, 11, 2)])
        self.assertEqual([o['occurrenceNumber'] for o in occurrences[:3]], [1, 2, 3])

    def test_progress_review_occurrences_use_twelve_week_interval(self):
        review_id = self._create_review('PROG-A', name='Progress Review', interval=12, unit='weeks')
        template = self._template_row(review_id)
        occurrences = review_application_learner_occurrences.resolve_learner_occurrences(
            template, learner_id=1, learner_status=None,
            learner_start_date=date(2026, 8, 2),
            window_start=date(2026, 1, 1), window_end=date(2027, 6, 1),
        )
        dates = [o['targetDate'] for o in occurrences[:2]]
        self.assertEqual(dates, [date(2026, 8, 2) + timedelta(weeks=12),
                                  date(2026, 8, 2) + timedelta(weeks=24)])

    # ------------------------------------------------------------------ C

    def test_disabled_review_produces_no_occurrences(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months', enabled=False)
        template = self._template_row(review_id)
        occurrences = review_application_learner_occurrences.resolve_learner_occurrences(
            template, learner_id=1, learner_status=None,
            learner_start_date=date(2026, 8, 2),
            window_start=date(2026, 1, 1), window_end=date(2027, 1, 1),
        )
        self.assertEqual(occurrences, [])

    # ------------------------------------------------------------------ D

    def test_ineligible_learner_status_produces_no_occurrences(self):
        review_id = self._create_review(
            'PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months',
            applicableStatuses=['Active'],
        )
        template = self._template_row(review_id)
        occurrences = review_application_learner_occurrences.resolve_learner_occurrences(
            template, learner_id=1, learner_status='Withdrawn',
            learner_start_date=date(2026, 8, 2),
            window_start=date(2026, 1, 1), window_end=date(2027, 1, 1),
        )
        self.assertEqual(occurrences, [])

        eligible = review_application_learner_occurrences.resolve_learner_occurrences(
            template, learner_id=1, learner_status='Active',
            learner_start_date=date(2026, 8, 2),
            window_start=date(2026, 1, 1), window_end=date(2027, 1, 1),
        )
        self.assertTrue(eligible)

    # ------------------------------------------------------------------ E

    def test_occurrence_count_limits_total_occurrences(self):
        review_id = self._create_review(
            'PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months',
            occurrenceCount=5,
        )
        template = self._template_row(review_id)
        occurrences = review_application_learner_occurrences.resolve_learner_occurrences(
            template, learner_id=1, learner_status=None,
            learner_start_date=date(2026, 1, 1),
            window_start=date(2026, 1, 1), window_end=date(2030, 1, 1),
        )
        self.assertEqual(len(occurrences), 5)

    def test_null_occurrence_count_is_unlimited(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        template = self._template_row(review_id)
        occurrences = review_application_learner_occurrences.resolve_learner_occurrences(
            template, learner_id=1, learner_status=None,
            learner_start_date=date(2020, 1, 1),
            window_start=date(2020, 1, 1), window_end=date(2030, 1, 1),
        )
        self.assertGreater(len(occurrences), 5)

    # -------------------------------------------------------------- F/G/H

    def test_conditional_field_does_not_block_completion_when_hidden(self):
        sections = [{
            'title': 'General',
            'fields': [{
                'title': 'Any issues?', 'fieldType': 'boolean_case_block', 'required': True,
                'yesFields': [{'title': 'Explain', 'fieldType': 'text', 'required': True}],
                'noFields': [],
            }],
        }]
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months', sections=sections)
        template = self._template_row(review_id)
        instance = review_application_instance_creation.ensure_review_instance(
            template, learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )

        parent_field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        review_application_instance_answers.save_review_instance_answers(instance, {parent_field_id: 'no'}, actor='coach@example.com')
        instance = self._start(instance)
        ok, errors = review_application_instance_lifecycle.complete_review_instance(instance, actor='coach@example.com')
        self.assertTrue(ok, errors)

    def test_required_visible_field_blocks_completion_when_unanswered(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        template = self._template_row(review_id)
        instance = review_application_instance_creation.ensure_review_instance(
            template, learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        instance = self._start(instance)
        ok, errors = review_application_instance_lifecycle.complete_review_instance(instance, actor='coach@example.com')
        self.assertFalse(ok)
        self.assertIn('fields', errors)

        field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        review_application_instance_answers.save_review_instance_answers(instance, {field_id: 'All good.'}, actor='coach@example.com')
        instance = review_infrastructure_instance_rows.get_review_instance(instance['id'])
        ok, errors = review_application_instance_lifecycle.complete_review_instance(instance, actor='coach@example.com')
        self.assertTrue(ok, errors)

    # ---------------------------------------------------------------- I/K

    def test_draft_answer_survives_reload(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        template = self._template_row(review_id)
        instance = review_application_instance_creation.ensure_review_instance(
            template, learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        review_application_instance_answers.save_review_instance_answers(instance, {field_id: 'Draft note'}, actor='coach@example.com')

        reloaded = review_infrastructure_instance_rows.get_review_instance(instance['id'])
        definition = review_application_instance_definitions.review_instance_form_definition(reloaded)
        saved_answer = definition['sections'][0]['fields'][0]['answer']
        self.assertEqual(saved_answer, 'Draft note')

    def _planning_instance(self, *, occurrence=1, template=None, learner_id=1):
        if template is None:
            review_id = self._create_review('PROG-A', name='Target planning MCM', interval=1, unit='months')
            template = self._template_row(review_id)
        return review_application_instance_creation.ensure_review_instance(
            template, learner_id=learner_id, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=occurrence, target_date=date(2026, 8 + occurrence, 2), coach_email='coach@example.com',
        )

    def test_structured_targets_round_trip_and_do_not_change_another_learner(self):
        instance = self._planning_instance()
        other = self._planning_instance(template=self._template_row(instance['review_template_id']), learner_id=2)
        targets = [{'id': 'goal-1', 'focus': ' Action ', 'evidence': 'Evidence', 'dueAt': '2026-10-01T10:00:00+01:00'}]
        review_application_instance_answers.save_review_instance_answers(instance, {TARGETS_KEY: targets})
        reloaded = review_application_instance_definitions.review_instance_form_definition(instance)
        self.assertEqual(reloaded['mcmPlanning']['targets'][0]['dueAt'], '2026-10-01T09:00:00Z')
        self.assertEqual(reloaded['mcmPlanning']['targets'][0]['focus'], 'Action')
        self.assertEqual(review_infrastructure_instance_rows.get_review_instance_answers(other['id']), {})

    def test_invalid_targets_cannot_partially_overwrite_other_answers(self):
        instance = self._planning_instance()
        field_id = review_infrastructure_template_rows.get_review_field_rows(instance['review_template_id'])[0]['id']
        review_application_instance_answers.save_review_instance_answers(instance, {field_id: 'Existing note'})
        with self.assertRaises(ValueError):
            review_application_instance_answers.save_review_instance_answers(instance, {field_id: 'Wrong change', TARGETS_KEY: [None]})
        answers = review_infrastructure_instance_rows.get_review_instance_answers(instance['id'])
        self.assertEqual(views.as_json_value(answers[field_id]['answer'], None), 'Existing note')
        self.assertNotIn(TARGETS_KEY, answers)

    def test_target_follow_up_changes_current_review_only_and_rejects_wrong_previous(self):
        previous = self._planning_instance()
        targets = [{'id': 'goal-1', 'focus': 'Action', 'evidence': 'Evidence', 'dueAt': '2026-09-15T09:00:00Z'}]
        review_application_instance_answers.save_review_instance_answers(previous, {TARGETS_KEY: targets})
        views.update_rows(review_infrastructure_instance_relations.REVIEW_INSTANCES_TABLE, 'id = %s', [previous['id']], {'status': 'completed'})
        current = self._planning_instance(occurrence=2, template=self._template_row(previous['review_template_id']))
        before = review_infrastructure_instance_rows.get_review_instance_answers(previous['id'])
        outcome = {'previousInstanceId': previous['id'], 'statuses': {'goal-1': 'achieved'}}
        saved = review_application_instance_answers.save_review_instance_answers(current, {OUTCOMES_KEY: outcome})
        self.assertEqual(saved['mcmPlanning']['previousTargets'], targets)
        self.assertEqual(saved['mcmPlanning']['previousOutcomes'], {'goal-1': 'achieved'})
        self.assertEqual(before, review_infrastructure_instance_rows.get_review_instance_answers(previous['id']))
        with self.assertRaises(ValueError):
            review_application_instance_answers.save_review_instance_answers(current, {OUTCOMES_KEY: {**outcome, 'previousInstanceId': 'unrelated'}})
        with self.assertRaises(ValueError):
            review_application_instance_answers.save_review_instance_answers(previous, {TARGETS_KEY: []})
        for role in ('participant', 'employer'):
            with self.subTest(role=role), self.assertRaises(PermissionError):
                review_application_instance_answers.save_review_instance_answers_for_role(current, {OUTCOMES_KEY: outcome}, role)

    def test_incomplete_target_can_be_drafted_but_cannot_be_submitted(self):
        instance = self._planning_instance()
        field_id = review_infrastructure_template_rows.get_review_field_rows(instance['review_template_id'])[0]['id']
        self._start(instance)
        instance = review_infrastructure_instance_rows.get_review_instance(instance['id'])
        answers = {field_id: 'Existing notes', TARGETS_KEY: [{'id': 'one', 'focus': 'Action', 'evidence': '', 'dueAt': ''}]}
        review_application_instance_answers.save_review_instance_answers(instance, answers)
        ok, errors = review_application_instance_lifecycle.complete_review_instance(instance)
        self.assertFalse(ok)
        self.assertIn('Complete the focus', errors['status'][0])
        self.assertEqual(review_infrastructure_instance_rows.get_review_instance(instance['id'])['status'], 'in-progress')

    def test_respondent_role_may_answer_only_its_own_opted_in_fields(self):
        review_id = self._create_review(
            'PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months',
            sections=[{'title': 'General', 'fields': [
                {'title': 'Learner note', 'fieldType': 'text', 'required': False, 'configuration': {'respondentRoles': ['participant']}},
                {'title': 'Coach only note', 'fieldType': 'text', 'required': False},
            ]}],
        )
        instance = review_application_instance_creation.ensure_review_instance(
            self._template_row(review_id), learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        field_rows = review_infrastructure_template_rows.get_review_field_rows(review_id)
        learner_field_id = next(row['id'] for row in field_rows if row['title'] == 'Learner note')
        coach_field_id = next(row['id'] for row in field_rows if row['title'] == 'Coach only note')

        updated = review_application_instance_answers.save_review_instance_answers_for_role(
            instance, {learner_field_id: 'My own update'}, 'participant', actor='learner@example.com',
        )
        saved = {field['title']: field['answer'] for section in updated['sections'] for field in section['fields']}
        self.assertEqual(saved['Learner note'], 'My own update')

        with self.assertRaisesMessage(PermissionError, coach_field_id):
            review_application_instance_answers.save_review_instance_answers_for_role(
                review_infrastructure_instance_rows.get_review_instance(instance['id']),
                {coach_field_id: 'Not mine to answer'}, 'participant', actor='learner@example.com',
            )
        with self.assertRaisesMessage(PermissionError, learner_field_id):
            review_application_instance_answers.save_review_instance_answers_for_role(
                review_infrastructure_instance_rows.get_review_instance(instance['id']),
                {learner_field_id: 'Not mine either'}, 'employer', actor='employer@example.com',
            )
        # The coach is never restricted by respondentRoles -- both fields
        # remain answerable through the ordinary unrestricted save.
        review_application_instance_answers.save_review_instance_answers(
            review_infrastructure_instance_rows.get_review_instance(instance['id']),
            {coach_field_id: 'Coach can always answer'}, actor='coach@example.com',
        )

    def test_send_for_signatures_saves_and_freezes_the_same_final_answers(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        instance = review_application_instance_creation.ensure_review_instance(
            self._template_row(review_id), learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        instance = self._start(instance)
        field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        ok, errors = review_application_instance_lifecycle.complete_review_instance(
            instance, actor='coach@example.com', answers={field_id: 'Exact final summary wording'},
        )
        self.assertTrue(ok, errors)
        submitted = review_application_instance_definitions.review_instance_form_definition(
            review_infrastructure_instance_rows.get_review_instance(instance['id'])
        )
        self.assertEqual(submitted['instance']['status'], review_domain_instance_rules.STATUS_AWAITING_SIGNATURE)
        self.assertEqual(submitted['sections'][0]['fields'][0]['answer'], 'Exact final summary wording')
        with self.assertRaisesMessage(ValueError, 'Submitted review answers cannot be changed'):
            review_application_instance_answers.save_review_instance_answers(
                instance, {field_id: 'Late stale replacement'}, actor='coach@example.com',
            )

    def test_stale_save_rechecks_locked_status_before_writing(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        instance = review_application_instance_creation.ensure_review_instance(
            self._template_row(review_id), learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        stale_in_progress = self._start(instance)
        field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        review_infrastructure_instance_rows.force_review_instance_status_for_tests(
            instance['id'], review_domain_instance_rules.STATUS_AWAITING_SIGNATURE, actor='concurrent-submit',
        )
        with self.assertRaisesMessage(ValueError, 'Submitted review answers cannot be changed'):
            review_application_instance_answers.save_review_instance_answers(
                stale_in_progress, {field_id: 'Must not be written'}, actor='stale-request',
            )
        self.assertIsNone(
            review_application_instance_definitions.review_instance_form_definition(
                review_infrastructure_instance_rows.get_review_instance(instance['id'])
            )['sections'][0]['fields'][0]['answer']
        )

    def test_ensure_review_instance_is_idempotent(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        template = self._template_row(review_id)
        first = review_application_instance_creation.ensure_review_instance(
            template, learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        second = review_application_instance_creation.ensure_review_instance(
            template, learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        self.assertEqual(first['id'], second['id'])
        rows = views.fetch_all(
            f"select count(*) as c from {views.table_name(review_infrastructure_instance_relations.REVIEW_INSTANCES_TABLE)} where review_template_id = %s",
            [review_id],
        )
        self.assertEqual(rows[0]['c'], 1)

    def test_saved_signature_is_returned_after_reload_without_signing_other_roles(self):
        review_id = self._create_review(
            'PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months',
            signatures={'advisor': True, 'participant': True, 'employer': False, 'referrer': False},
        )
        instance = review_application_instance_creation.ensure_review_instance(
            self._template_row(review_id), learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        instance = self._start(instance)
        field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        review_application_instance_answers.save_review_instance_answers(instance, {field_id: 'Discussed progress'}, actor='coach@example.com')
        instance = review_infrastructure_instance_rows.get_review_instance(instance['id'])
        ok, errors = review_application_instance_lifecycle.complete_review_instance(instance, actor='coach@example.com')
        self.assertTrue(ok, errors)
        mark = 'data:image/png;base64,iVBORw0KGgo='
        review_application_instance_signatures.record_review_instance_signature(
            review_infrastructure_instance_rows.get_review_instance(instance['id']), 'participant',
            signed_by='learner@example.com', signed_name='Learner One', signature=mark,
        )

        definition = review_application_instance_definitions.review_instance_form_definition(review_infrastructure_instance_rows.get_review_instance(instance['id']))
        self.assertEqual(definition['instance']['status'], review_domain_instance_rules.STATUS_AWAITING_SIGNATURE)
        learner = definition['signatures']['participant']
        self.assertTrue(learner['signed'])
        self.assertEqual(learner['signedName'], 'Learner One')
        self.assertTrue(learner['signedAt'])
        self.assertEqual(learner['signature'], mark)
        self.assertFalse(definition['signatures']['advisor']['signed'])
        self.assertIsNone(definition['signatures']['advisor']['signature'])
        self.assertIsNone(definition['signatures']['employer']['signature'])

    def test_mcm_pdf_becomes_available_only_after_the_final_signature(self):
        from curriculum_api.review_management.tests.tests_review_pdf import sample_definition, SAMPLE_INFORMATION
        from curriculum_api.review_management.api.pdf_responses import mcm_pdf_response
        review_id = self._create_review(
            'PROG-A', name='Monthly learner catch-up', interval=1, unit='months',
            signatures={'advisor': True, 'participant': True, 'employer': False, 'referrer': False},
        )
        instance = review_application_instance_creation.ensure_review_instance(
            self._template_row(review_id), learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 15), coach_email='coach@example.com',
        )
        instance = self._start(instance)
        field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        review_application_instance_answers.save_review_instance_answers(instance, {field_id: 'Saved coaching notes'})
        ok, errors = review_application_instance_lifecycle.complete_review_instance(review_infrastructure_instance_rows.get_review_instance(instance['id']))
        self.assertTrue(ok, errors)
        mark = sample_definition()['signatures']['participant']['signature']
        coach_signed = review_application_instance_signatures.record_review_instance_signature(
            review_infrastructure_instance_rows.get_review_instance(instance['id']), 'advisor',
            signed_by='coach@example.com', signed_name='Sample coach', signature=mark,
        )
        self.assertFalse(coach_signed['pdf']['available'])
        self.assertEqual(mcm_pdf_response(coach_signed, SAMPLE_INFORMATION).status_code, 409)
        learner_signed = review_application_instance_signatures.record_review_instance_signature(
            review_infrastructure_instance_rows.get_review_instance(instance['id']), 'participant',
            signed_by='learner@example.com', signed_name='Sample learner', signature=mark,
        )
        self.assertTrue(learner_signed['pdf']['available'])
        self.assertEqual(mcm_pdf_response(learner_signed, SAMPLE_INFORMATION).status_code, 200)
        with self.assertRaises(ValueError):
            review_application_instance_answers.save_review_instance_answers(review_infrastructure_instance_rows.get_review_instance(instance['id']), {field_id: 'Changed after signing'})

    def test_signature_image_is_not_inferred_for_unsigned_or_historical_acknowledgements(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        instance = review_application_instance_creation.ensure_review_instance(
            self._template_row(review_id), learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        views.insert_row(review_infrastructure_instance_relations.REVIEW_INSTANCE_SIGNATURES_TABLE, {
            'id': 'REVIS-UNSIGNED', 'review_instance_id': instance['id'], 'role': 'advisor',
            'signed_name': 'Coach One', 'signature': 'data:image/png;base64,iVBORw0KGgo=',
        })
        definition = review_application_instance_definitions.review_instance_form_definition(instance)
        self.assertFalse(definition['signatures']['advisor']['signed'])
        self.assertIsNone(definition['signatures']['advisor']['signature'])

        views.update_rows(review_infrastructure_instance_relations.REVIEW_INSTANCE_SIGNATURES_TABLE, 'id = %s', ['REVIS-UNSIGNED'], {
            'signed_at': views.datetime.utcnow(), 'signature': 'signed',
        })
        definition = review_application_instance_definitions.review_instance_form_definition(instance)
        self.assertTrue(definition['signatures']['advisor']['signed'])
        self.assertEqual(definition['signatures']['advisor']['signature'], 'signed')

    # ---------------------------------------------------------------- M

    def test_completed_instance_keeps_its_frozen_question_after_template_edit(self):
        review_id = self._create_review('PROG-A', name='Monthly Coaching Meeting', interval=1, unit='months')
        template = self._template_row(review_id)
        instance = review_application_instance_creation.ensure_review_instance(
            template, learner_id=1, learner_kind='commercial', programme_id='PROG-A',
            occurrence_number=1, target_date=date(2026, 9, 2), coach_email='coach@example.com',
        )
        field_id = review_infrastructure_template_rows.get_review_field_rows(review_id)[0]['id']
        review_application_instance_answers.save_review_instance_answers(instance, {field_id: 'Answered before the edit'}, actor='coach@example.com')
        instance = self._start(instance)
        ok, _ = review_application_instance_lifecycle.complete_review_instance(instance, actor='coach@example.com')
        self.assertTrue(ok)

        # Curriculum renames the question after completion.
        _updated, errors = review_api_commands.update_review(review_id, {
            'sections': [{'title': 'General', 'fields': [{'title': 'Renamed after completion', 'fieldType': 'text', 'required': True,
                          'configuration': {'semanticKey': 'meeting_summary'}}]}],
        }, actor='curriculum-admin')
        self.assertIsNone(errors, errors)

        completed_instance = review_infrastructure_instance_rows.get_review_instance(instance['id'])
        frozen_definition = review_application_instance_definitions.review_instance_form_definition(completed_instance)
        self.assertEqual(frozen_definition['sections'][0]['fields'][0]['title'], 'Notes')
        self.assertEqual(frozen_definition['sections'][0]['fields'][0]['answer'], 'Answered before the edit')
        # The display title, unlike the question set, stays live.
        review_api_commands.update_review(review_id, {'name': 'Monthly Coaching Review'}, actor='curriculum-admin')
        frozen_definition = review_application_instance_definitions.review_instance_form_definition(review_infrastructure_instance_rows.get_review_instance(instance['id']))
        self.assertEqual(frozen_definition['template']['name'], 'Monthly Coaching Review')
