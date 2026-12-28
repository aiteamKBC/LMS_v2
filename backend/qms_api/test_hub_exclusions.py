"""Synthetic Quality Hub account-scope checks. No live data or model calls."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from . import hub_lecture_pilot as pilot
from .hub_calls import lecture_calls
from .hub_sources import inventory
from .hub_teaching import lecture_detail, participation
from .hub_views import calls, history
from .test_hub_teaching import SESSION, START, part


PROFILE = dict(learner_key='8', email='internal@example.invalid')


class HubExclusionTests(SimpleTestCase):
    @patch('qms_api.hub_sources.excluded_profiles', return_value=[PROFILE])
    @patch('qms_api.hub_sources.apply_attendance')
    @patch('qms_api.hub_sources._occurrences')
    def test_account_filter_precedes_checks_and_applies_to_detail(self, occurrences, check, profiles):
        keep = dict(learner_key='9', learner_name='Same Name', lms=None)
        remove = dict(learner_key='8', learner_name='Same Name', lms=None)
        occurrences.return_value = [keep, remove, dict(lms={'learner_key': '8'}, unlinked=True)]
        self.assertEqual(list(inventory()), [keep])
        check.assert_called_once_with([keep])
        occurrences.return_value = [remove]
        self.assertEqual(list(inventory('detail')), [])

    @patch('qms_api.hub_views.excluded_profiles', return_value=[PROFILE, dict(learner_key='10', email=None)])
    @patch('qms_api.hub_views.external')
    def test_call_quality_and_history_never_expose_lookup_emails(self, external, profiles):
        for reader, key in [(history, 'history'), (calls, 'calls')]:
            external.return_value = [dict(id=str(i), lookup_email=email, recordings=[], line=None, seconds=30)
                                     for i, email in enumerate([PROFILE['email'], None, 'other@example.invalid'])]
            records = reader()[key]
            self.assertEqual([r['id'] for r in records], ['1', '2'])
            self.assertTrue(all('lookup_email' not in r for r in records))

    @override_settings(INTEGRATIONS_TEST_MODE=False)
    @patch.dict('os.environ', ENGAGEMENT_DATABASE_URL='mocked')
    @patch('qms_api.hub_calls.external')
    @patch('qms_api.hub_calls.lms')
    def test_only_internal_absence_link_is_omitted(self, read, external):
        call = dict(module='Workshop', session_date='2026-10-01', ledger=None, date='2026-10-02',
                    employee='Agent', answered=True, time='11:00', seconds=30)
        external.return_value = [dict(call, ref=k, id=k, learner=k) for k in ('1', '2')]
        read.return_value = [dict(ref=k, learner=k, id='lecture', title='Workshop', session_date=call['session_date'],
                                  date=call['session_date'], group='G', excluded_at=START if k == '1' else None)
                             for k in ('1', '2')]
        self.assertEqual([r['id'] for r in lecture_calls()['lectureCalls']], ['2'])

    @patch('qms_api.hub_teaching.saved_lectures')
    @patch('qms_api.hub_teaching.lecture_inputs')
    @patch('qms_api.hub_teaching.lecture_attendance')
    @patch('qms_api.hub_lecture_pilot.lecture_inputs')
    @patch('qms_api.hub_lecture_pilot.lecture_attendance')
    def test_saved_evidence_stays_verifiable_and_future_prompts_omit_internal_speech(
            self, roster, inputs, read, detail_inputs, saved):
        row = dict(SESSION, actual_start=START, actual_end=START + timedelta(hours=2),
                   tutor_name='Tutor', title='Workshop')
        parts = [part(90)]
        parts[0]['metadata']['lmsTranscriptTimeline']['cues'].append(
            dict(start=5400, end=5405, speaker='Internal', text='Remove this speech'))
        inputs.return_value = detail_inputs.return_value = row, parts
        register = [dict(display_name='Tutor', email=row['tutor'], learner=None),
                    dict(display_name='Internal', email=PROFILE['email'], learner=8),
                    dict(display_name='Other', email='other@example.invalid', learner=9)]
        roster.return_value = read.return_value = register
        before = pilot.prepare('demo')
        answers = {k: dict(rating=pilot.choices(v)[0], reason='Structure', clips=[1])
                   for k, v in pilot.observations().items()}
        job = SimpleNamespace(created_at=START, source_version=before['source'], model=pilot.MODEL,
                              result=pilot.validate(answers, before))
        saved.return_value.filter.return_value.first.return_value = job
        register[1]['excluded_at'] = START + timedelta(days=1)
        self.assertNotIn('Remove this speech', str(pilot.prepare('demo')['body']))
        report = lecture_detail('demo')
        self.assertEqual(report['participation'], dict(spoke=0, attended=1, percent=0))
        self.assertEqual(report['state'], 'Completed')
        self.assertIn('original register', report['reason'])
        row['title'] = 'Evidence changed'
        self.assertEqual(lecture_detail('demo')['state'], 'Timing assessed')
        register[2]['display_name'] = 'Internal'
        self.assertIsNone(participation({'internal'}, register, row['tutor']))
