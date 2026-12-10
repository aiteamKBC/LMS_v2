"""Exercise normalized Coach writes using fresh, synthetic in-memory tables.

These checks cover ORM mapping, not PostgreSQL constraints or concurrent writes.
Signals are replaced to keep audit/outbox integrations outside this unit fixture.
"""
from contextlib import ExitStack
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

from django.db import connections
from django.db.backends.sqlite3.base import DatabaseWrapper
from django.db.models.signals import post_save, pre_save

from coach_api.models import CoachManualAttendance, ImportedReviewInstance


class DomainIdentitySqliteTests(TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        configuration = deepcopy(connections['default'].settings_dict)
        configuration.update(ENGINE='django.db.backends.sqlite3', NAME=':memory:', OPTIONS={})
        self.connection = DatabaseWrapper(configuration, alias='default')
        self.connection.ensure_connection()
        self.stack.callback(self.connection.connection.close)
        self.stack.enter_context(patch.object(connections._connections, 'default', self.connection))
        self.stack.enter_context(patch.object(pre_save, 'send', return_value=[]))
        self.stack.enter_context(patch.object(post_save, 'send', return_value=[]))
        self.first, self.second = UUID(int=1), UUID(int=2)
        with self.connection.cursor() as cursor:
            cursor.execute("ATTACH DATABASE ':memory:' AS curriculum")
            cursor.execute("ATTACH DATABASE ':memory:' AS Learner")
            cursor.execute('CREATE TABLE curriculum.coaches (id char(32) PRIMARY KEY, email text, name text)')
            cursor.executemany('INSERT INTO curriculum.coaches VALUES (%s,%s,%s)', [
                (self.first.hex, 'coach@example.invalid', 'First coach'),
                (self.second.hex, 'other@example.invalid', 'Second coach'),
            ])
            cursor.execute('CREATE TABLE "Learner".learners (id integer PRIMARY KEY, enrolment_id integer, email text, full_name text)')
            cursor.executemany('INSERT INTO "Learner".learners VALUES (%s,%s,%s,%s)', [
                (12, 77, 'learner@example.invalid', 'Synthetic learner'),
                (77, 300, 'another@example.invalid', 'Another learner'),
            ])
            for model in (ImportedReviewInstance, CoachManualAttendance):
                fields = []
                for field in model._meta.concrete_fields:
                    column = self.connection.ops.quote_name(field.column)
                    definition = f'{column} {field.db_type(self.connection)}'
                    if field.primary_key:
                        definition += ' PRIMARY KEY'
                    fields.append(definition)
                cursor.execute(f'CREATE TABLE {self.connection.ops.quote_name(model._meta.db_table)} ({",".join(fields)})')

    def test_review_round_trip_and_partial_save_do_not_write_legacy_display_columns(self):
        record = ImportedReviewInstance.objects.using('default').create(
            owner_email=' COACH@example.invalid ', learner_profile_id=12, event_key='imported-review:test',
            answers={'retained': 'answer'}, status='awaiting-signature')
        loaded = ImportedReviewInstance.objects.using('default').get(pk=record.pk)
        self.assertEqual(loaded.owner_email, 'coach@example.invalid')
        self.assertEqual(loaded.owner_coach_id, self.first.hex)
        loaded.meeting_intelligence = {'summary': 'Synthetic summary'}
        loaded.save(using='default', update_fields=['meeting_intelligence'])
        again = ImportedReviewInstance.objects.using('default').get(pk=record.pk)
        self.assertEqual(again.answers, {'retained': 'answer'})
        self.assertEqual(again.status, 'awaiting-signature')
        self.assertEqual(again.meeting_intelligence, {'summary': 'Synthetic summary'})

    def test_existing_handover_changes_owner_filter_and_preserves_review(self):
        record = ImportedReviewInstance.objects.using('default').create(
            owner_email='coach@example.invalid', learner_profile_id=12, event_key='imported-review:test',
            answers={'retained': 'answer'})
        record = ImportedReviewInstance.objects.using('default').get(pk=record.pk)
        record.owner_email = 'other@example.invalid'
        record.save(using='default', update_fields=['owner_email', 'updated_at'])
        self.assertFalse(ImportedReviewInstance.objects.using('default').filter(owner_email='coach@example.invalid').exists())
        self.assertEqual(ImportedReviewInstance.objects.using('default').get(owner_email='other@example.invalid').answers,
                         {'retained': 'answer'})

    def test_manual_attendance_uses_explicit_enrolment_bridge(self):
        record = CoachManualAttendance.objects.using('default').create(
            owner_email='coach@example.invalid', enrolment_id=77, learner_profile_id=12,
            learner_name='Obsolete copied name', learner_email='obsolete@example.invalid',
            session_date='2026-11-01', session_title='Synthetic session', module_name='Module',
            status='present', created_by='coach@example.invalid')
        loaded = CoachManualAttendance.objects.using('default').get(pk=record.pk)
        self.assertEqual(loaded.learner_profile_id, 12)
        self.assertEqual(loaded.enrolment_id, 77)
        self.assertEqual(loaded.learner_name, 'Synthetic learner')
        self.assertEqual(loaded.learner_email, 'learner@example.invalid')
        self.assertFalse(CoachManualAttendance.objects.using('default').filter(learner_profile_id=77).exists())
