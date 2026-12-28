from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from .hub_teaching import checklist, cited_excerpts, evaluate, lecture_attendance, lecture_detail, lecture_id, participation
from .hub_views import hub, teaching
from . import hub_lecture_pilot as pilot


START = datetime(2025, 3, 1, 10, tzinfo=timezone.utc)
SESSION = dict(id='demo', scheduled_start=START, scheduled_end=START + timedelta(hours=2),
               tutor='tutor@example.invalid', live_session_id='series', module_catalogue_id='module')


def part(minutes, offset=0, speaker='Tutor'):
    return dict(occurrence_id='demo', created_datetime=START + timedelta(minutes=offset),
                metadata={'lmsTranscriptTimeline': {'version': 1, 'cues': [
                    dict(start=0, end=minutes * 60, speaker=speaker, text='Private lecture text')]}})


def grades(report):
    return {i['id']: i['rating'] for i in report['criteria'] if i['rating'] is not None}


class LectureChecklistTests(SimpleTestCase):
    @patch('qms_api.hub_teaching.lecture_attendance')
    @patch('qms_api.hub_lecture_pilot.lecture_inputs')
    @patch('qms_api.hub_lecture_pilot.lecture_attendance')
    def test_pilot_redaction_clips_and_saved_report(self, attendance, inputs, read_attendance):
        row = dict(SESSION, actual_start=START, actual_end=START + timedelta(hours=2),
                   tutor_name='Private Tutor', title='Workshop')
        parts = [part(90)]
        parts[0]['metadata']['lmsTranscriptTimeline']['cues'].append(
            dict(start=5400, end=5401, speaker='Student', text='Student account@example.invalid'))
        inputs.return_value = row, parts
        attendance.return_value = read_attendance.return_value = [
            dict(display_name='Tutor', email=row['tutor'], learner=None),
            dict(display_name='Student', email='student@example.invalid', learner=1)]
        ctx = pilot.prepare('demo')
        self.assertNotIn('Private', str(ctx['body']))
        self.assertNotIn('example.invalid', str(ctx['body']))
        self.assertNotIn('Student', ctx['body']['messages'][1]['content'].split('"transcript":')[-1])
        answers = {k: dict(rating=pilot.choices(v)[0], reason='Good structure.', clips=[1])
                   for k, v in pilot.observations().items()}
        self.assertEqual(len(answers), 13)
        for bad in [dict(clips=[2]), dict(clips=[1, 1]), dict(rating='N/A'), dict(rating='Met')]:
            with self.assertRaises(ValueError):
                pilot.validate({**answers, 'criterion-1': {**answers['criterion-1'], **bad}}, ctx)
        job = SimpleNamespace(result=pilot.validate(answers, ctx), model=pilot.MODEL, source_version=ctx['source'])
        with patch('qms_api.hub_teaching.lecture_inputs', return_value=(row, parts)), patch(
                'qms_api.hub_teaching.saved_lectures') as saved:
            saved.return_value.filter.return_value.first.return_value = job
            report = lecture_detail('demo')
            self.assertEqual(report['state'], 'Completed')
            self.assertEqual(len(grades(report)), 15)
            self.assertEqual(grades(report)['duration'], 'Not Met')
            self.assertEqual(report['criteria'][0]['clips'], [dict(start=0, end=5400)])
            self.assertNotIn('Private lecture text', str(report))
            opened = lecture_detail('demo', include_evidence=True)
            self.assertEqual(opened['criteria'][0]['clips'], [
                dict(start=0, end=5400, speaker='Tutor', text='Private lecture text')])
            self.assertNotIn('example.invalid', str(opened))
            self.assertNotIn('Private lecture text', str(job.result))
            row['tutor_name'] = 'Changed'
            self.assertEqual(len(grades(lecture_detail('demo'))), 2)
            self.assertNotIn('Private lecture text', str(lecture_detail('demo', include_evidence=True)))
        for invalid in [[], [part(10)], [part(100, speaker='Unknown')]]:
            inputs.return_value = row, invalid
            self.assertIsNone(pilot.prepare('demo'))

    def test_citations_use_exact_active_ranges_across_transcript_parts(self):
        first = START + timedelta(seconds=1.225)
        parts = [part(20), part(1, 21), part(1, 21, 'Student')]
        parts[0]['metadata']['lmsTranscriptTimeline']['cues'][0]['start'] = 1.225
        parts[2]['metadata']['lmsRetainedDuplicate'] = dict(version=1, targetOccurrenceId='elsewhere')
        observations = {'criterion-1': dict(clips=[dict(start=1258.775, end=1318.775),
                                                  dict(start=0, end=1198.774)])}
        self.assertEqual(cited_excerpts(parts, first, observations), {
            (1258.775, 1318.775): dict(text='Private lecture text', speaker='Tutor')})
        parts.append(part(1, 21, 'Another speaker'))
        self.assertFalse(cited_excerpts(parts, first, observations)[1258.775, 1318.775])

    @patch('openai.OpenAI')
    @patch('qms_api.hub_lecture_pilot.transaction.get_autocommit', return_value=True)
    @patch('qms_api.hub_lecture_pilot.HubAnalysis.objects')
    @patch('qms_api.hub_lecture_pilot.lms', return_value=[])
    @patch('qms_api.hub_lecture_pilot.prepare')
    def test_pilot_limits_and_no_retry(self, prepare, read, jobs, autocommit, client):
        prepare.return_value = dict(source='new', session='lecture:demo', body={})
        with self.assertRaises(ValueError):
            pilot.submit('demo', 4, 'new')
        self.assertEqual(pilot.submit('demo', 1, 'old'), 'ineligible')
        self.assertEqual(pilot.submit('demo', 1, 'new'), 'already recorded')
        client.assert_not_called()
        jobs.filter.return_value.exists.return_value = False
        send = client.return_value.chat.completions.create
        send.side_effect = TimeoutError()
        self.assertEqual(pilot.submit('demo', 1, 'new'), 'TimeoutError')
        self.assertEqual(client.call_args.kwargs['max_retries'], 0)
        send.assert_called_once()
        self.assertEqual(jobs.create.return_value.status, 'failed')

    @patch('qms_api.hub_views.HubAnalysis')
    @patch('qms_api.hub_views.lms')
    def test_tutor_group_key_keeps_namesakes_separate_without_exposing_addresses(self, read, jobs):
        sessions = [
            dict(tutor='Tutor', tutor_email=' tutor1@example.invalid '),
            dict(tutor='Dr Tutor', tutor_email='TUTOR1@example.invalid'),
            dict(tutor='Tutor', tutor_email='tutor2@example.invalid'),
            dict(tutor='Tutor', tutor_email=None),
        ]
        for i, row in enumerate(sessions):
            row['id'] = str(i)
        sessions[1].update(actual_start=START, actual_end=START + timedelta(minutes=87))
        sessions[2].update(actual_start=START, actual_end=START)
        read.side_effect = [sessions, [
            dict(occurrence_id='1', metadata={}),
            dict(occurrence_id='2', metadata={'lmsRetainedDuplicate': {'version': 1, 'targetOccurrenceId': '1'}}),
        ]]
        jobs.objects.filter.return_value.order_by.return_value.values_list.return_value = [(lecture_id('2'), 'failed')]
        with patch('qms_api.hub_views.saved_lectures') as saved:
            saved.return_value.values_list.return_value = [lecture_id('1')]
            rows = teaching()['teaching']
        self.assertEqual([r['id'] for r in rows if r.get('unified')], ['1'])
        self.assertEqual(rows[1]['score'], 'Completed')
        self.assertNotIn('example.invalid', str(rows))
        self.assertEqual(rows[0]['tutorKey'], rows[1]['tutorKey'])
        self.assertNotEqual(rows[0]['tutorKey'], rows[2]['tutorKey'])
        self.assertIsNone(rows[3]['tutorKey'])
        self.assertEqual([r['heldSeconds'] for r in rows], [None, 5220, None, None])
        self.assertEqual([r['actualStart'] for r in rows], [None, START.isoformat(), None, None])
        self.assertEqual([r['recordingLinked'] for r in rows], [False, True, False, False])
        self.assertEqual(rows[2]['analysisStatus'], 'failed')
        self.assertNotIn('metadata', str(rows))

    def test_rubric_keeps_both_scales_and_merges_repeated_questions(self):
        items = checklist()
        self.assertEqual(len(items), 15)
        self.assertEqual(len({i['id'] for i in items}), 15)
        self.assertEqual(len({p for i in items[:11] for p in i['prompts']}), 7)
        self.assertEqual([i['id'] for i in items[:11] if i['allowNa']],
                         ['criterion-8', 'criterion-9', 'criterion-10', 'criterion-11'])
        for i in items[:11]:
            self.assertEqual(list(i['descriptors']), ['Gold', 'Green', 'Amber', 'Red'])
        for i in items[11:]:
            self.assertEqual(list(i['descriptors']), ['Met', 'Not Met'] if i['id'] == 'punctuality'
                             else ['Met', 'Partially Met', 'Not Met'])

    def test_short_and_missing_evidence_get_no_grades(self):
        short = evaluate(SESSION, [part(19)], [])
        self.assertEqual(short['state'], 'Not delivered')
        self.assertFalse(grades(short))
        broken = part(50)
        broken['metadata']['lmsTranscriptTimeline']['cues'][0]['start'] = -1
        for session, parts in [(SESSION, []), (SESSION, [part(30), broken]),
                               (SESSION, [dict(part(30), created_datetime=None)]),
                               (dict(SESSION, scheduled_end=None), [part(120)]),
                               (dict(SESSION, scheduled_end='2999-01-01T00:00:00Z'), [part(5)])]:
            report = evaluate(session, parts, [])
            self.assertEqual(report['state'], 'Needs review')
            self.assertFalse(grades(report))
            self.assertIsNone(report['participation'])

    def test_early_meeting_does_not_extend_transcript_or_change_grades(self):
        start = START - timedelta(hours=1)
        end = START + timedelta(minutes=87, seconds=35)
        session = dict(SESSION, actual_start=start.replace(tzinfo=None), actual_end=end)
        parts = [part(87, offset=0.25)]
        report = evaluate(session, parts, [])
        self.assertEqual((report['actualStart'], report['actualEnd']), (start, end))
        self.assertEqual((report['scheduledStart'], report['scheduledEnd']), (START, SESSION['scheduled_end']))
        self.assertEqual(report['first'], START + timedelta(seconds=15))
        self.assertEqual(report['last'], START + timedelta(minutes=87, seconds=15))
        self.assertEqual(report['minutes'], 87)
        self.assertEqual(grades(report), {'duration': 'Not Met', 'punctuality': 'Not Met'})

    def test_meeting_and_transcript_times_are_independent(self):
        session = dict(SESSION, actual_start=START, actual_end=START + timedelta(hours=2))
        report = evaluate(session, [], [])
        self.assertEqual(report['actualStart'], START)
        self.assertEqual(report['actualEnd'], session['actual_end'])
        self.assertEqual(report['scheduledStart'], START)
        self.assertEqual(report['scheduledEnd'], SESSION['scheduled_end'])
        self.assertNotIn('first', report)
        self.assertFalse(grades(report))
        for end in (None, START, START - timedelta(hours=1), '2999-01-01T00:00:00Z'):
            report = evaluate(dict(session, actual_end=end), [part(60)], [])
            self.assertIsNone(report['actualStart'])
            self.assertIsNone(report['actualEnd'])
            self.assertEqual(report['first'], START)
            self.assertEqual(report['last'], START + timedelta(hours=1))
        unscheduled = evaluate(dict(session, scheduled_end=None), [part(60)], [])
        self.assertNotIn('scheduledStart', unscheduled)
        self.assertNotIn('scheduledEnd', unscheduled)
        self.assertEqual(unscheduled['first'], START)
        self.assertFalse(grades(unscheduled))

    def test_duration_uses_rounded_span(self):
        for minutes, grade in [(20, 'Not Met'), (94, 'Not Met'), (94.6, 'Partially Met'),
                               (95, 'Partially Met'), (104, 'Partially Met'), (105, 'Met')]:
            with self.subTest(minutes=minutes):
                report = evaluate(SESSION, [part(minutes)], [])
                self.assertEqual(grades(report)['duration'], grade)
                self.assertEqual(set(grades(report)), {'duration', 'punctuality'})

    def test_punctuality_tolerance_is_inclusive_and_directional(self):
        for offset, duration, grade in [(20, 80, 'Met'), (21, 90, 'Not Met'),
                                        (0, 99, 'Not Met'), (-5, 130, 'Met')]:
            report = evaluate(SESSION, [part(duration, offset)], [])
            self.assertEqual(grades(report)['punctuality'], grade)

    def test_multiple_transcript_parts_and_retired_copy(self):
        old = part(180)
        old['metadata']['lmsRetainedDuplicate'] = dict(version=1, targetOccurrenceId='elsewhere')
        report = evaluate(SESSION, [part(10, 95), old, part(30)], [])
        self.assertEqual(report['minutes'], 105)
        self.assertNotIn('Private lecture text', str(report))

    def test_participation_counts_distinct_learners_and_never_grades_them(self):
        tutor = dict(display_name='Tutor', email=SESSION['tutor'], learner=None)
        guest = dict(display_name='Visitor', email='', learner=None)
        one = dict(display_name='First', email='one@example.invalid', learner=1)
        two = dict(display_name='Second', email='two@example.invalid', learner=2)
        rows = [tutor, guest, one, one, two]
        report = evaluate(SESSION, [part(30), part(60, 30, 'FIRST'), part(15, 90, 'Visitor')], rows)
        self.assertEqual(report['participation'], dict(spoke=1, attended=2, percent=50))
        self.assertNotIn('criterion-3', grades(report))
        self.assertNotIn('example.invalid', str(report))
        for unverified in [rows[1:], [tutor, guest], rows + [dict(guest, display_name='First')]]:
            self.assertIsNone(participation({'first'}, unverified, SESSION['tutor']))
        self.assertIsNone(participation({'unknown'}, rows, SESSION['tutor']))
        self.assertIsNone(evaluate(SESSION, [part(90, speaker='')], rows)['participation'])

    @patch('qms_api.hub_teaching.identity_rules', return_value=[])
    @patch('qms_api.hub_teaching.attendance_identity_link_rows', return_value=[])
    @patch('qms_api.hub_teaching.attendance_alias_rows')
    @patch('qms_api.hub_teaching.lms')
    def test_reviewed_alias_must_match_same_register(self, read, aliases, links, rules):
        register = [dict(learner_profile_id=1, learner_email='one@example.invalid')]
        raw = [dict(id=42, occurrence_id='demo', display_name='First', email='alias@example.invalid')]
        aliases.return_value = [dict(alias_email=raw[0]['email'], canonical_email=register[0]['learner_email'],
                                     learner_profile_id=1)]
        read.side_effect = [register, raw, register, raw]
        self.assertEqual(lecture_attendance(SESSION)[0]['learner'], 1)
        self.assertEqual(read.call_args_list[0].args[1], ['demo', 'series', 'module'])
        links.assert_called_once_with(['demo'])
        rules.assert_called_once_with(['module'])
        aliases.return_value[0]['learner_profile_id'] = 2
        self.assertEqual(lecture_attendance(SESSION), [])

    @patch('qms_api.hub_teaching.lms', return_value=[])
    def test_missing_or_excluded_session_stops_before_evidence_lookup(self, read):
        self.assertIsNone(lecture_detail('missing'))
        self.assertEqual(read.call_count, 1)

    @patch('qms_api.hub_teaching.lecture_attendance')
    @patch('qms_api.hub_teaching.lms')
    def test_only_eligible_lectures_load_participation(self, read, attendance):
        read.side_effect = [[SESSION], [], [SESSION], [part(10)], [SESSION], [part(105)]]
        self.assertEqual(lecture_detail('demo')['state'], 'Needs review')
        self.assertEqual(lecture_detail('demo')['state'], 'Not delivered')
        attendance.assert_not_called()
        attendance.return_value = []
        self.assertEqual(lecture_detail('demo')['state'], 'Timing assessed')
        attendance.assert_called_once_with(SESSION)

    @patch('login.permissions.authenticate_request', return_value=SimpleNamespace(role='admin'))
    @patch('login.permissions._accesses_of', return_value=set())
    @patch('qms_api.hub_views.lecture_detail', return_value=None)
    def test_lecture_access_and_input_validation(self, detail, access, auth):
        factory = RequestFactory()
        request = factory.get('/?id=demo&role=super-admin&evidence=1')
        self.assertEqual(hub(request, 'lecture').status_code, 403)
        access.return_value = {'super-admin'}
        self.assertEqual(hub(factory.get('/?id=../../'), 'lecture').status_code, 400)
        detail.assert_not_called()
        self.assertEqual(hub(request, 'lecture').status_code, 404)
        detail.assert_called_with('demo', include_evidence=True)
        detail.return_value = evaluate(SESSION, [part(105)], [])
        response = hub(request, 'lecture')
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        hub(factory.get('/?id=demo'), 'lecture')
        detail.assert_called_with('demo', include_evidence=False)
