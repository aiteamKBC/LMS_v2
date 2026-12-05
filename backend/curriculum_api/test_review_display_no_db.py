"""Public names and signed-document preservation, with no database or services."""
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase
from pypdf import PdfReader

from curriculum_api.review_management.application import instance_definitions as review_instances
from curriculum_api.review_display import display_metadata
from curriculum_api.review_management.infrastructure.pdf_renderer import render_review_pdf
from coach_api.migrated_review_pdf import review_pdf_data, stored_pdf_response
from coach_api.migrated_templates import snapshot_for, fingerprint
from coach_api.migrated_template_sync import synchronize_locked, snapshot_fingerprint


class ReviewDisplayTests(SimpleTestCase):
    def template(self, family='MCM'):
        return SimpleNamespace(pk=1, scope='GLOBAL', programme_key='', review_family=family,
            name='Phase B.5 validation MCM', definition_json={'sections': [
                {'key': 'discussion', 'title': 'Discussion', 'fields': [
                    {'key': 'answer', 'title': 'Learner response', 'aptemType': 13, 'order': 0}]}]})

    def test_names_come_from_type_and_topics_are_not_discarded(self):
        for classification, label in [('mcm', 'Monthly Coaching Meeting'), ('progress_review', 'Progress Review'),
                                      ('PR_SKILLS_RADAR', 'Progress Review + Skills Radar')]:
            with self.subTest(classification=classification):
                self.assertEqual(display_metadata('Phase B.5 validation MCM', classification),
                                 {'displayName': label, 'displayTopic': None})
                self.assertEqual(display_metadata('Risk Management', classification)['displayTopic'], 'Risk Management')
                self.assertEqual(display_metadata('Test Driven Development', classification)['displayTopic'], 'Test Driven Development')
        self.assertEqual(display_metadata('Personal Support Plan', 'PSP'), {})

    def test_new_native_snapshot_keeps_internal_name_and_freezes_public_name(self):
        payload = {'name': 'MCM Custom Template', 'reviewTypeCode': 'mcm', 'sections': [], 'signatures': {}}
        original = deepcopy(payload)
        with patch.object(review_instances, 'review_template_detail_payload', return_value=payload):
            result = review_instances.build_definition_snapshot({'id': 'template-1'})
        self.assertEqual(result['displayName'], 'Monthly Coaching Meeting')
        self.assertEqual(result['name'], payload['name'])
        self.assertEqual(payload, original)

    def test_legacy_definition_version_does_not_change_until_metadata_is_adopted(self):
        original = {'name': 'Global MCM', 'sections': [], 'templateSource': {'family': 'MCM'}}
        old_version = fingerprint({key: original.get(key) for key in ('sections', 'name', 'templateSource', 'otjh', 'signatures')})
        self.assertEqual(snapshot_fingerprint(original), old_version)
        self.assertNotEqual(snapshot_fingerprint({**original, **display_metadata(original['name'], 'MCM')}), old_version)

    def test_native_edits_add_label_without_rewriting_answers_or_frozen_history(self):
        snapshot = {'name': 'Phase B.5 validation PR', 'reviewTypeCode': 'progress_review', 'sections': [], 'signatures': {}}
        original = deepcopy(snapshot)
        for status, signatures in [('completed', {}), ('awaiting-signature', {}),
                                   ('in-progress', {'advisor': {'signed_at': '2026-12-01'}}), ('in-progress', {})]:
            with self.subTest(status=status, signatures=signatures):
                result = review_instances.effective_review_definition_snapshot(
                    {'id': 'review-1', 'status': status}, snapshot=snapshot, live_snapshot=snapshot,
                    answers_by_field={}, signatures_by_role=signatures)
                if status == 'in-progress' and not signatures:
                    self.assertEqual(result['displayName'], 'Progress Review')
                else:
                    self.assertEqual(result, snapshot)
                self.assertEqual(snapshot, original)

    def test_migrated_sync_updates_only_working_snapshot_and_preserves_answers(self):
        template = self.template()
        old = snapshot_for(template)
        old.pop('displayName'); old.pop('displayTopic')
        for status in ('completed', 'awaiting-signature', 'in-progress'):
            with self.subTest(status=status):
                overlay = SimpleNamespace(status=status, migrated_template_id=1, template_snapshot=deepcopy(old),
                    learner_id=7, answers={'answer': 'Original learner response'}, meeting_intelligence={}, save=Mock())
                with patch('coach_api.migrated_template_sync.lock_template_family') as lock, \
                     patch('coach_api.migrated_template_sync.resolve_template', return_value=template), \
                     patch('coach_api.migrated_skills_radar.expand_snapshot', side_effect=lambda snapshot, *args, **kwargs: snapshot):
                    changed = synchronize_locked(overlay, 'MCM', '')
                self.assertEqual(overlay.answers, {'answer': 'Original learner response'})
                if status == 'in-progress':
                    self.assertTrue(changed)
                    self.assertEqual(overlay.template_snapshot['displayName'], 'Monthly Coaching Meeting')
                else:
                    self.assertFalse(changed)
                    lock.assert_not_called()
                    overlay.save.assert_not_called()
                    self.assertEqual(overlay.template_snapshot, old)

    def test_new_migrated_pdf_metadata_and_old_snapshot_stay_distinct(self):
        new = snapshot_for(self.template('PR_SKILLS_RADAR'))
        old = deepcopy(new); old.pop('displayName'); old.pop('displayTopic')
        for snapshot in (old, new):
            overlay = SimpleNamespace(template_snapshot=snapshot, answers={}, status='completed', completed_at=None)
            definition, _ = review_pdf_data(overlay, {}, learner_name='Example Learner', learner_email='',
                programme='Example Programme', scheduled_date='2026-12-02', coach_name='Example Coach')
            self.assertEqual(definition['template']['name'], snapshot['name'])
            self.assertEqual(definition['template'].get('displayName'), snapshot.get('displayName'))
        self.assertEqual(new['displayName'], 'Progress Review + Skills Radar')

    def test_pdf_uses_frozen_public_label_only_when_present(self):
        for public in (False, True):
            template = {'name': 'Phase B.5 validation MCM', 'reviewTypeCode': 'mcm'}
            if public:
                template.update(display_metadata('Risk Management', 'mcm'))
            definition = {'template': template, 'instance': {'status': 'completed'}, 'sections': [], 'signatures': {}}
            pdf = render_review_pdf(definition, {'name': 'Example Learner'}, signature_roles=(),
                                    mcm_summary_block=False, rag_history_block=False)
            text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
            self.assertIn('Monthly Coaching Meeting' if public else 'Phase B.5 validation MCM', text)
            if public:
                self.assertNotIn('Phase B.5', text)
                self.assertIn('Risk Management', text)

    def test_existing_signed_pdf_is_returned_byte_for_byte(self):
        original = b'%PDF-existing-signed-document'
        overlay = SimpleNamespace(template_snapshot={'templateSource': {'family': 'MCM'}}, event_key='imported-review:1', pk=1)
        response = stored_pdf_response(overlay, SimpleNamespace(pdf_bytes=original))
        self.assertEqual(response.content, original)
