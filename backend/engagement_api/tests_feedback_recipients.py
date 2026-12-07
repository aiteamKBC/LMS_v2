"""Recipient reports compile real learner SQL and resolve canonical placements.

Only result rows are synthetic. Database access is forbidden, so selecting a
removed model field or lazily reading placements cannot be hidden by a queryset
mock or reach a real learner database.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
from unittest import mock

from django.core.exceptions import EmptyResultSet
from django.test import SimpleTestCase

from learner_api.models import EnrolmentUser, LearnerProfile, PlacementProgramme
from . import feedback
from .models import FeedbackAssignment, FeedbackDelivery, FeedbackDeliveryRecipient, FeedbackForm, FeedbackResponse


class RecipientPlacementTests(SimpleTestCase):
    def setUp(self):
        self.learners = [EnrolmentUser(id=7, username='Synthetic Apprentice', email='apprentice@example.test',
                                       learner_type='apprenticeship'),
                         EnrolmentUser(id=8, username='Synthetic Commercial', email='commercial@example.test',
                                       learner_type='commercial')]
        programme = PlacementProgramme(programme_id='synthetic-programme', name='Current Programme')
        self.profiles = [LearnerProfile(id=100 + row.id, enrolment_id=row.id,
                                       programme_record=programme, cohort_record=None, group_record=None)
                         for row in self.learners]
        for learner in self.learners:
            learner._state.db = 'enrolment'
        self.form = FeedbackForm(id=91, title='Synthetic wellbeing', form_type='mid_module')
        self.stamp = datetime(2026, 12, 7, 9, tzinfo=timezone.utc)

    @contextmanager
    def sources(self, *, recipients=(), assignments=(), responses=(), profiles=None):
        base = EnrolmentUser.all_learners.all()
        learners = self.learners

        class CompiledLearners:
            def __init__(self, query, ids=None):
                self.query, self.ids = query, ids

            def filter(self, **kwargs):
                return CompiledLearners(self.query.filter(**kwargs), set(map(str, kwargs['id__in'])))

            def __iter__(self):
                try:
                    self.query.query.get_compiler(using='enrolment').as_sql()
                except EmptyResultSet:
                    return iter(())
                return iter(row for row in learners if self.ids is None or str(row.id) in self.ids)

        family = mock.MagicMock()
        family.values_list.return_value = [self.form.id]
        deliveries = mock.MagicMock()
        deliveries.filter.return_value.order_by.return_value = list(recipients)
        manual = mock.MagicMock()
        manual.order_by.return_value = list(assignments)
        placements = mock.MagicMock()
        placements.select_related.return_value.only.return_value.filter.return_value = (
            self.profiles if profiles is None else profiles)
        with (
            mock.patch.object(feedback.FeedbackForm.objects, 'filter', return_value=family),
            mock.patch.object(feedback.FeedbackDeliveryRecipient.objects, 'select_related', return_value=deliveries),
            mock.patch.object(feedback.FeedbackAssignment.objects, 'filter', return_value=manual),
            mock.patch.object(feedback.FeedbackResponse.objects, 'filter', return_value=list(responses)),
            mock.patch.object(EnrolmentUser.all_learners, 'only',
                              side_effect=lambda *fields: CompiledLearners(base.only(*fields))),
            mock.patch.object(LearnerProfile.objects, 'using', return_value=placements) as placement_reads,
        ):
            yield placement_reads

    def test_module_recipients_keep_saved_programme_and_use_canonical_fallback(self):
        delivery = FeedbackDelivery(id=3, form=self.form, occurrence_key='synthetic-module-check',
                                    module_name='Synthetic Module', available_at=self.stamp)
        recipients = [FeedbackDeliveryRecipient(id=1, delivery=delivery, enrolment_id='7',
                                                programme='Programme at assignment', assigned_at=self.stamp,
                                                available_at=self.stamp),
                      FeedbackDeliveryRecipient(id=2, delivery=delivery, enrolment_id='8',
                                                programme='', assigned_at=self.stamp, available_at=self.stamp)]
        response = FeedbackResponse(form=self.form, delivery=delivery, enrolment_id='7', status='completed')
        with self.sources(recipients=recipients, responses=[response]) as read:
            rows = feedback._form_recipient_rows(self.form)
        self.assertEqual([row['learnerId'] for row in rows], ['7', '8'])
        self.assertEqual([row['programme'] for row in rows], ['Programme at assignment', 'Current Programme'])
        self.assertEqual([row['responseStatus'] for row in rows], ['completed', 'not_started'])
        self.assertEqual([row['source'] for row in rows], ['module_assignment', 'module_assignment'])
        read.assert_called_once_with('enrolment')

    def test_manual_assignment_reads_only_its_owner_and_missing_placement_is_empty(self):
        self.form.form_type = 'general'
        assignment = FeedbackAssignment(form=self.form, target_type='learner', target_id='8', assigned_at=self.stamp)
        with self.sources(assignments=[assignment], profiles=[]) as read:
            rows = feedback._form_recipient_rows(self.form)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['learnerId'], '8')
        self.assertEqual(rows[0]['programme'], '')
        self.assertEqual(rows[0]['source'], 'manual')
        read.assert_called_once_with('enrolment')

    def test_all_learners_assignment_keeps_both_learner_types(self):
        self.form.form_type = 'general'
        assignment = FeedbackAssignment(form=self.form, target_type='all_learners', assigned_at=self.stamp)
        with self.sources(assignments=[assignment]) as read:
            rows = feedback._form_recipient_rows(self.form)
        self.assertEqual({row['learnerId'] for row in rows}, {'7', '8'})
        self.assertEqual({row['programme'] for row in rows}, {'Current Programme'})
        read.assert_called_once_with('enrolment')
