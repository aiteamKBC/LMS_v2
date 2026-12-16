"""Missing optional Review FKs must use SQL NULL, never an empty ID."""
from datetime import date
from unittest.mock import patch

from django.db import models
from django.test import SimpleTestCase

from .models import CoachCalendarEvent


class CalendarReviewLinkTests(SimpleTestCase):
    def record(self, **links):
        return CoachCalendarEvent(event_key='synthetic-review', owner_coach_id='synthetic-coach',
            learner_profile_id=42, target_date=date(2026, 12, 17), event_type='mcr', **links)

    def test_first_save_uses_null_for_absent_review_links(self):
        for links in ({}, {'review_template_id': '', 'review_instance_id': ''},
                      {'review_template_id': None, 'review_instance_id': None}):
            with self.subTest(links=links):
                record = self.record(**links)
                with patch.object(models.Model, 'save'):
                    record.save()
                self.assertIsNone(record.review_template_id)
                self.assertIsNone(record.review_instance_id)

    def test_nonempty_links_are_preserved_for_database_validation(self):
        record = self.record(review_template_id='REV-SYNTHETIC', review_instance_id='REVI-SYNTHETIC')
        with patch.object(models.Model, 'save'):
            record.save()
        self.assertEqual(record.review_template_id, 'REV-SYNTHETIC')
        self.assertEqual(record.review_instance_id, 'REVI-SYNTHETIC')

    def test_partial_update_does_not_load_or_clear_omitted_links(self):
        record = CoachCalendarEvent.from_db('default', ['id', 'owner_coach_id'], [7, 'synthetic-coach'])
        record.notes = 'Synthetic notes'
        with patch.object(models.Model, 'save') as save:
            record.save(update_fields=['notes'])
        self.assertNotIn('review_instance_id', record.__dict__)
        self.assertNotIn('review_template_id', record.__dict__)
        self.assertEqual(save.call_args.kwargs['update_fields'], {'notes'})

    def test_explicit_link_clear_uses_null_without_clearing_other_link(self):
        record = self.record(review_template_id='REV-SYNTHETIC', review_instance_id='')
        with patch.object(models.Model, 'save') as save:
            record.save(update_fields=['review_instance_id'])
        self.assertIsNone(record.review_instance_id)
        self.assertEqual(record.review_template_id, 'REV-SYNTHETIC')
        self.assertEqual(save.call_args.kwargs['update_fields'], {'review_instance_id'})
