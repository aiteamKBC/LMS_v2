"""Module delivery freshness and history on isolated synthetic records."""
from datetime import date, datetime, timedelta, timezone
import importlib
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from django.apps import apps
from django.db import DatabaseError, connection
from django.test import RequestFactory, override_settings
from django.test.utils import CaptureQueriesContext

from learner_api.models import EnrolmentUser
from . import module_feedback as modules
from .models import FeedbackDelivery, FeedbackDeliveryRecipient, FeedbackForm, FeedbackResponse


class ModuleFeedbackTests(unittest.TestCase):
    def setUp(self):
        assert connection.vendor == 'sqlite' and connection.settings_dict['NAME'] == ':memory:'
        with connection.cursor() as cursor:
            for model in reversed(list(apps.get_app_config('engagement_api').get_models())):
                cursor.execute(f'DELETE FROM {connection.ops.quote_name(model._meta.db_table)}')
            cursor.execute(f'DELETE FROM {connection.ops.quote_name(EnrolmentUser._meta.db_table)}')
        self.now = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        self.module = dict(module_catalogue_id='synthetic-module', title='Synthetic module',
            start_date=date(2026, 11, 1), end_date=date(2026, 12, 1),
            programme_id='p1', programme_name='Programme', cohort_id='c1', cohort_name='Cohort',
            group_id='g1', group_name='Group')
        self.forms = {phase: FeedbackForm.objects.create(title=label, form_type=phase,
            delivery_scope='all_modules', status='published', created_by='Staff',
            published_at=datetime(2026, 11, 1, tzinfo=timezone.utc), instructions='Large instructions ' * 500)
            for phase, label in modules.MODULE_FORM_TYPES.items()}
        self.memberships = {'901': {'synthetic-module'}}
        self.addCleanup(patch.stopall)
        patch.object(modules, 'active_modules', side_effect=lambda: [self.module]).start()
        self.membership_read = patch.object(modules, 'module_memberships',
            side_effect=lambda wanted, learner_id: self.memberships).start()
        patch.object(modules.timezone, 'now', return_value=self.now).start()
        def placements(records):
            records = list(records)
            for record in records:
                record.__dict__['_placement_names'] = ('New programme' if record.pk == 901 else 'Other programme', None, None)
            return records
        self.placement_read = patch.object(modules, 'with_placements', side_effect=placements).start()

    def existing(self, phase='mid_module', member='901', **fields):
        checkpoint = modules.module_feedback_date(self.module['start_date'], self.module['end_date'], phase)
        delivery, _ = FeedbackDelivery.objects.get_or_create(occurrence_key=f'module:{phase}:synthetic-module',
            defaults=dict(form=self.forms[phase], attendance_source='module_dates',
                          module_catalogue_id='synthetic-module', available_at=checkpoint))
        recipient = FeedbackDeliveryRecipient.objects.create(delivery=delivery, enrolment_id=member,
            learner_name='Saved name', programme='Saved programme', available_at=checkpoint, **fields)
        return delivery, recipient

    def learners(self):
        EnrolmentUser.all_learners.bulk_create([
            EnrolmentUser(id=901, username='New learner', email='synthetic@example.test', programme_id='synthetic-programme-1'),
            EnrolmentUser(id=902, username='', email='fallback@example.test', programme_id='synthetic-programme-2'),
        ])

    def test_unchanged_sync_uses_compact_rows_and_skips_learner_directory(self):
        for phase in self.forms:
            self.existing(phase)
        with patch.object(EnrolmentUser.all_learners, 'filter', side_effect=AssertionError('Unused directory read')), \
                CaptureQueriesContext(connection) as captured:
            modules.sync_module_feedback()
        selects = [row['sql'] for row in captured if row['sql'].startswith('SELECT')]
        self.assertEqual(len(selects), 3)
        self.assertFalse(any('"instructions"' in sql or '"learner_name"' in sql for sql in selects))
        self.assertEqual(FeedbackDeliveryRecipient.objects.count(), 2)
        self.assertEqual(FeedbackDeliveryRecipient.objects.first().learner_name, 'Saved name')
        self.membership_read.assert_called_once_with({'synthetic-module'}, None)

    def test_new_recipients_read_names_once_and_retry_does_not_duplicate(self):
        self.learners()
        self.memberships['902'] = {'synthetic-module'}
        with CaptureQueriesContext(connection) as captured:
            modules.sync_module_feedback()
        directory = [row for row in captured if row['sql'].startswith('SELECT') and
                     EnrolmentUser._meta.db_table in row['sql']]
        self.assertEqual(len(directory), 1)
        self.placement_read.assert_called_once()
        self.assertEqual(FeedbackDelivery.objects.count(), 2)
        self.assertEqual(FeedbackDeliveryRecipient.objects.count(), 4)
        self.assertEqual(set(FeedbackDeliveryRecipient.objects.filter(enrolment_id='902').values_list(
            'learner_name', 'programme')), {('fallback@example.test', 'Other programme')})
        with patch.object(EnrolmentUser.all_learners, 'filter', side_effect=AssertionError('Unused directory read')):
            modules.sync_module_feedback()
        self.assertEqual(FeedbackDeliveryRecipient.objects.count(), 4)

    def test_generated_titles_use_an_em_dash(self):
        self.learners()
        modules.sync_module_feedback()
        for phase, label in modules.MODULE_FORM_TYPES.items():
            delivery = FeedbackDelivery.objects.get(occurrence_key=f'module:{phase}:synthetic-module')
            self.assertEqual(delivery.session_title, f'Synthetic module \u2014 {label}')

    def test_title_migration_repairs_only_exact_generated_titles_and_is_idempotent(self):
        rows = []
        for phase, label in modules.MODULE_FORM_TYPES.items():
            delivery, recipient = self.existing(phase)
            delivery.module_name = 'Synthetic module'
            delivery.session_title = f'Synthetic module \u00e2\u20ac\u201d {label}'
            delivery.save()
            rows.append((delivery, recipient, label))
        untouched = []
        for source, key, title in [
            ('module_dates', 'module:end_module:correct', 'Synthetic module \u2014 End-module Feedback'),
            ('module_dates', 'module:end_module:custom', 'Custom \u00e2\u20ac\u201d title'),
            ('verified_attendance', 'module:end_module:lecture', 'Synthetic module \u00e2\u20ac\u201d End-module Feedback'),
            ('module_dates', 'unrelated', 'Synthetic module \u00e2\u20ac\u201d End-module Feedback'),
        ]:
            delivery = FeedbackDelivery.objects.create(form=self.forms['end_module'],
                attendance_source=source, occurrence_key=key, module_catalogue_id=key.split(':')[-1],
                module_name='Synthetic module', session_title=title, available_at=self.now)
            untouched.append((delivery.pk, title))
        before = list(FeedbackDelivery.objects.order_by('pk').values())
        recipients_before = list(FeedbackDeliveryRecipient.objects.order_by('pk').values())
        migration = importlib.import_module('engagement_api.migrations.0033_module_feedback_title_encoding')
        with connection.schema_editor() as editor:
            migration.repair_titles(apps, editor)
            migration.repair_titles(apps, editor)
        for delivery, recipient, label in rows:
            delivery.refresh_from_db()
            self.assertEqual(delivery.session_title, f'Synthetic module \u2014 {label}')
        for pk, title in untouched:
            self.assertEqual(FeedbackDelivery.objects.get(pk=pk).session_title, title)
        after = list(FeedbackDelivery.objects.order_by('pk').values())
        for records in (before, after):
            for record in records:
                record.pop('session_title')
        self.assertEqual(after, before)
        self.assertEqual(list(FeedbackDeliveryRecipient.objects.order_by('pk').values()), recipients_before)

    def test_membership_changes_are_fresh_and_restore_existing_recipients(self):
        rows = [self.existing(phase)[1] for phase in self.forms]
        self.memberships.clear()
        modules.sync_module_feedback()
        self.assertEqual(FeedbackDeliveryRecipient.objects.filter(revoked_at=self.now).count(), 2)
        self.memberships['901'] = {'synthetic-module'}
        modules.sync_module_feedback()
        self.assertEqual(FeedbackDeliveryRecipient.objects.filter(revoked_at__isnull=True).count(), 2)
        self.assertEqual(list(FeedbackDeliveryRecipient.objects.values_list('id', flat=True)), [r.id for r in rows])

    def test_reschedule_moves_only_recipients_without_started_responses(self):
        self.existing('end_module')
        self.existing('end_module', member='902')
        delivery, started = self.existing()
        _, unstarted = self.existing(member='902')
        self.memberships['902'] = {'synthetic-module'}
        FeedbackResponse.objects.create(form=delivery.form, delivery=delivery, enrolment_id='901', status='in_progress')
        previous = started.available_at
        self.module['start_date'] = date(2026, 11, 3)
        modules.sync_module_feedback()
        started.refresh_from_db()
        unstarted.refresh_from_db()
        self.assertEqual(started.available_at, previous)
        self.assertEqual(unstarted.available_at,
            modules.module_feedback_date(self.module['start_date'], self.module['end_date'], 'mid_module'))
        self.assertEqual((unstarted.learner_name, unstarted.programme), ('Saved name', 'Saved programme'))
        FeedbackResponse.objects.filter(delivery=delivery, enrolment_id='901').update(status='completed')
        self.module['start_date'] = date(2026, 11, 5)
        modules.sync_module_feedback()
        started.refresh_from_db()
        self.assertEqual(started.available_at, previous)

    def test_failed_directory_read_is_visible_and_rolls_back_new_delivery(self):
        with patch.object(EnrolmentUser.all_learners, 'filter', side_effect=DatabaseError('Synthetic read failure')):
            with self.assertRaises(DatabaseError):
                modules.sync_module_feedback()
        self.assertFalse(FeedbackDelivery.objects.exists())
        self.assertFalse(FeedbackDeliveryRecipient.objects.exists())

    def test_only_current_published_templates_launch_deliveries(self):
        FeedbackForm.objects.update(is_current=False)
        FeedbackForm.objects.create(title='Draft', form_type='mid_module', status='draft', created_by='Staff')
        modules.sync_module_feedback()
        self.membership_read.assert_not_called()
        self.assertFalse(FeedbackDelivery.objects.exists())

    def test_learner_sync_only_revokes_that_learners_recipient(self):
        for phase in self.forms:
            self.existing(phase)
            self.existing(phase, member='902')
        self.memberships.clear()
        modules.sync_module_feedback('901')
        self.assertEqual(FeedbackDeliveryRecipient.objects.filter(enrolment_id='901', revoked_at=self.now).count(), 2)
        self.assertEqual(FeedbackDeliveryRecipient.objects.filter(enrolment_id='902', revoked_at__isnull=True).count(), 2)
        self.membership_read.assert_called_once_with({'synthetic-module'}, '901')

    @override_settings(FEEDBACK_SYNC_SECONDS=0)
    def test_learner_list_resolves_plan_once_per_read_and_rechecks_after_a_skipped_sync(self):
        from . import feedback
        from .models import FeedbackReviewDelivery

        for phase in self.forms:
            delivery, _ = self.existing(phase)
        FeedbackResponse.objects.create(form=delivery.form, delivery=delivery, learner_id='902', status='completed')
        own = FeedbackResponse.objects.create(form=delivery.form, delivery=delivery, learner_id='901', status='in_progress')
        form = FeedbackForm.objects.create(title='Review', form_type='post_progress_review', status='published',
                                           created_by='Staff')
        review = FeedbackReviewDelivery.objects.create(form=form, learner_id='901', source_review_id=1,
                                                      review_type='PR', completed_at=self.now)
        submitted = FeedbackResponse.objects.create(form=form, review_delivery=review, learner_id='901', status='completed')
        account = SimpleNamespace(role='admin', subject_type='staff', subject_id=15)
        request = RequestFactory().get('/', {'learnerId': '901'})
        with patch('engagement_api.permissions.authenticate_request', return_value=account), \
                patch.object(feedback, '_sync_review_feedback_deliveries'):
            with CaptureQueriesContext(connection) as captured:
                rows = json.loads(feedback.learner_forms(request).content)['forms']
            self.assertCountEqual([(item['responseId'], item['status']) for item in rows],
                                  [(None, 'not_started'), (own.pk, 'in_progress'), (submitted.pk, 'completed')])
            self.membership_read.assert_called_once_with({'synthetic-module'}, '901')
            self.assertFalse(any('"instructions"' in query['sql'] for query in captured))
            self.memberships.clear()
            with patch.object(feedback, 'run_sync'):
                rows = json.loads(feedback.learner_forms(request).content)['forms']
            self.assertEqual([item['reviewDeliveryId'] for item in rows], [review.pk])
            self.assertEqual(self.membership_read.call_count, 2)

    def test_versions_stay_pinned_and_specific_template_wins_for_new_deliveries(self):
        self.existing('end_module')
        old, _ = self.existing()
        specific = FeedbackForm.objects.create(title='Specific version', form_type='mid_module',
            delivery_scope='module', module_catalogue_id='synthetic-module', status='published',
            created_by='Staff', published_at=self.now - timedelta(days=1))
        modules.sync_module_feedback()
        old.refresh_from_db()
        self.assertEqual(old.form_id, self.forms['mid_module'].id)
        # Removing only this synthetic occurrence permits testing a first delivery.
        FeedbackDeliveryRecipient.objects.filter(delivery=old).delete()
        old.delete()
        self.learners()
        modules.sync_module_feedback()
        self.assertEqual(FeedbackDelivery.objects.get(occurrence_key=old.occurrence_key).form_id, specific.id)

    def test_future_start_and_prelaunch_modules_are_not_backfilled(self):
        FeedbackForm.objects.update(start_date=self.now + timedelta(days=1))
        with patch.object(EnrolmentUser.all_learners, 'filter', side_effect=AssertionError('Unused directory read')):
            modules.sync_module_feedback()
        self.assertFalse(FeedbackDelivery.objects.exists())
        FeedbackForm.objects.update(start_date=None, published_at=self.now)
        modules.sync_module_feedback()
        self.assertFalse(FeedbackDelivery.objects.exists())

    def test_closed_delivery_keeps_recipients_unchanged(self):
        self.existing('end_module')
        delivery, _ = self.existing()
        FeedbackDelivery.objects.filter(pk=delivery.pk).update(status='closed')
        self.memberships.clear()
        modules.sync_module_feedback()
        self.assertIsNone(FeedbackDeliveryRecipient.objects.get(delivery=delivery).revoked_at)

    def test_checkpoint_preserves_london_dst_and_half_days(self):
        midpoint = modules.module_feedback_date(date(2026, 3, 28), date(2026, 3, 31), 'mid_module')
        self.assertEqual(midpoint.isoformat(), '2026-03-29T12:00:00+01:00')
        self.assertEqual(midpoint.astimezone(timezone.utc).hour, 11)
