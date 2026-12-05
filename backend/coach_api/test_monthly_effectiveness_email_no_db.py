"""Synthetic monthly coach mail tests; never connect or contact Microsoft."""
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase
from PIL import Image
from pypdf import PdfReader

from coach_api.monthly_effectiveness_delivery import cc_addresses, dispatch, due
from coach_api.monthly_effectiveness_report import build_report, report_window
from coach_api.monthly_effectiveness_render import chart_png, email_body, report_pdf
from login import email_azure


def review(identity, meeting, instant, rating, coach='one@example.invalid'):
    return {'id': identity, 'coachEmail': coach, 'coachName': 'Coach One',
            'startsAt': instant, 'meetingKey': meeting, 'formKey': 'MCM',
            'formTitle': 'Monthly form',
            'criteria': [{'id': 'planning', 'label': 'Planning', 'rating': rating}]}


class MonthlyEffectivenessReportTests(SimpleTestCase):
    def test_current_month_uses_prior_ratings_and_excludes_meetings_after_send_time(self):
        now = datetime(2026, 12, 25, 9, 2, tzinfo=ZoneInfo('Europe/London'))
        records = [
            review('nov', 'm1', '2026-11-30T11:00:00+00:00', 'red'),
            review('dec1', 'm2', '2026-12-01T11:00:00+00:00', 'amber'),
            review('dec2', 'm3', '2026-12-10T11:00:00+00:00', 'red'),
            review('late', 'm4', '2026-12-25T09:30:00+00:00', 'green'),
            review('other', 'm5', '2026-12-10T11:00:00+00:00', 'red', coach='two@example.invalid'),
        ]
        result = build_report(records, 'one@example.invalid', 'Coach One', now)
        self.assertEqual((result['meetings'], result['assessed'], result['red'], result['amber'], result['recurring']),
                         (2, 2, 1, 1, 1))
        self.assertEqual(result['trend'][-1], {'month': '2026-12', 'compared': 2,
                         'improved': 1, 'declined': 1, 'improvedPct': 50, 'declinedPct': 50})
        self.assertEqual(len(result['trend']), 6)
        self.assertEqual(len(result['forms'][0]['meetings']), 2)
        pdf = report_pdf(result, chart_png(result))
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
        self.assertIn('Monthly form', text)
        self.assertIn('Planning', text)
        self.assertIn('Red rate', text)

    def test_uk_month_boundary_and_zero_review_report_render(self):
        now = datetime(2026, 4, 25, 8, 1, tzinfo=timezone.utc)  # 09:01 BST
        start, cutoff = report_window(now)
        self.assertEqual((start.month, cutoff.hour, cutoff.utcoffset().total_seconds()), (4, 9, 3600))
        records = [review('march', 'm1', '2026-03-31T20:00:00+00:00', 'red'),
                   review('april', 'm2', '2026-03-31T23:30:00+00:00', 'amber')]
        result = build_report(records, 'one@example.invalid', 'Coach One', now)
        self.assertEqual(result['meetings'], 1)
        self.assertEqual(result['trend'][-1]['improvedPct'], 100)
        empty = build_report([], 'one@example.invalid', 'Coach One', now)
        self.assertEqual((empty['meetings'], empty['assessed'], empty['recurring']), (0, 0, 0))
        self.assertTrue(all(point['improvedPct'] is None for point in empty['trend']))
        chart = chart_png(empty)
        self.assertEqual(Image.open(BytesIO(chart)).size, (900, 310))
        pdf = report_pdf(empty, chart)
        text = '\n'.join(page.extract_text() for page in PdfReader(BytesIO(pdf)).pages)
        self.assertIn('Coach Effectiveness', text)
        self.assertIn('No completed quality reviews', text)
        body_text, html = email_body(empty)
        self.assertIn('Meetings reviewed: 0', body_text)
        self.assertIn('cid:coach-effectiveness-trend', html)


class MonthlyEffectivenessDeliveryTests(SimpleTestCase):
    def test_cc_is_resolved_from_the_three_named_staff_records(self):
        staff = [SimpleNamespace(username='Tina Wright', email='tina@example.invalid'),
                 SimpleNamespace(username='Mohamed Elmasry', email='mohamed@example.invalid'),
                 SimpleNamespace(username='Ella', email='ella@example.invalid')]
        with patch('coach_api.monthly_effectiveness_delivery.StaffUser.objects.filter') as query:
            query.return_value.only.return_value = staff
            self.assertEqual(cc_addresses(), [row.email for row in staff])
            query.return_value.only.return_value = staff[:-1]
            with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
                cc_addresses()

    def test_sends_each_active_coach_once_with_cc_pdf_and_inline_chart(self):
        now = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
        owners = [{'email': 'one@example.invalid', 'name': 'Coach One'},
                  {'email': 'zero@example.invalid', 'name': 'Coach Zero'}]
        records = [review('one', 'm1', '2026-12-01T11:00:00+00:00', 'red')]
        sent = []
        def sender(**kwargs):
            sent.append(kwargs)
            return True, None
        claimed = set()
        def reserve(month, address, cutoff):
            key = (month, address)
            if key in claimed:
                return False
            claimed.add(key)
            return True
        with patch('coach_api.monthly_effectiveness_delivery.claimed_coaches', return_value=set()), \
             patch('coach_api.monthly_effectiveness_delivery.claim', side_effect=reserve), \
             patch('coach_api.monthly_effectiveness_delivery.finish') as finish:
            args = {'now': now, 'sender': sender, 'reviews': records, 'coaches': owners,
                    'cc': ['tina@example.invalid', 'mohamed@example.invalid', 'ella@example.invalid']}
            first = dispatch(**args)
            second = dispatch(**args)
        self.assertEqual((first['accepted'], second['alreadyClaimed']), (2, 2))
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]['cc'], args['cc'])
        self.assertEqual(sent[0]['attachments'][0]['content_type'], 'application/pdf')
        self.assertEqual(sent[0]['attachments'][1]['content_id'], 'coach-effectiveness-trend')
        self.assertIn('Meetings reviewed: 0', sent[1]['text_body'])
        self.assertEqual(finish.call_count, 2)

    def test_each_message_and_attachment_contains_only_its_own_coach(self):
        now = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
        owners = [{'email': 'alpha@example.invalid', 'name': 'Coach Alpha'},
                  {'email': 'beta@example.invalid', 'name': 'Coach Beta'}]
        records = [
            {'id': 'alpha-prior', 'coachEmail': 'alpha@example.invalid', 'coachName': 'Coach Alpha',
             'startsAt': '2026-11-02T10:00:00+00:00', 'meetingKey': 'alpha-prior-meeting',
             'formKey': 'A_FORM', 'formTitle': 'Alpha private form',
             'criteria': [{'id': 'a', 'label': 'Alpha private criterion', 'rating': 'red'}]},
            {'id': 'alpha-1', 'coachEmail': 'alpha@example.invalid', 'coachName': 'Coach Alpha',
             'startsAt': '2026-12-02T10:00:00+00:00', 'meetingKey': 'alpha-meeting',
             'formKey': 'A_FORM', 'formTitle': 'Alpha private form',
             'criteria': [{'id': 'a', 'label': 'Alpha private criterion', 'rating': 'green'}]},
            {'id': 'beta-prior', 'coachEmail': 'beta@example.invalid', 'coachName': 'Coach Beta',
             'startsAt': '2026-11-03T10:00:00+00:00', 'meetingKey': 'beta-prior-meeting',
             'formKey': 'B_FORM', 'formTitle': 'Beta private form',
             'criteria': [{'id': 'b', 'label': 'Beta private criterion', 'rating': 'amber'}]},
            {'id': 'beta-1', 'coachEmail': 'beta@example.invalid', 'coachName': 'Coach Beta',
             'startsAt': '2026-12-03T10:00:00+00:00', 'meetingKey': 'beta-meeting',
             'formKey': 'B_FORM', 'formTitle': 'Beta private form',
             'criteria': [{'id': 'b', 'label': 'Beta private criterion', 'rating': 'red'}]},
        ]
        messages = []
        def capture(**kwargs):
            messages.append(kwargs)
            return True, None
        with patch('coach_api.monthly_effectiveness_delivery.claimed_coaches', return_value=set()), \
             patch('coach_api.monthly_effectiveness_delivery.claim', return_value=True), \
             patch('coach_api.monthly_effectiveness_delivery.finish'):
            result = dispatch(now=now, sender=capture, reviews=records, coaches=owners,
                              cc=['tina@example.invalid', 'mohamed@example.invalid', 'ella@example.invalid'])
        self.assertEqual(result['accepted'], 2)
        self.assertEqual(len(messages), 2)
        self.assertIn('1 of 1 improved (100%)', messages[0]['text_body'])
        self.assertIn('1 declined (100%)', messages[1]['text_body'])
        self.assertNotEqual(messages[0]['attachments'][1]['content'], messages[1]['attachments'][1]['content'])
        for message, own, other in zip(messages, ('Alpha', 'Beta'), ('Beta', 'Alpha')):
            self.assertEqual(message['to'], f'{own.lower()}@example.invalid')
            self.assertEqual(len(message['cc']), 3)
            pdf_text = '\n'.join(page.extract_text() for page in
                                 PdfReader(BytesIO(message['attachments'][0]['content'])).pages)
            for visible in (message['text_body'], message['html_body'], pdf_text):
                self.assertIn(f'Coach {own}', visible)
                self.assertNotIn(f'Coach {other}', visible)
                self.assertNotIn(f'{other} private', visible)
            self.assertIn(f'{own} private form', pdf_text)
            self.assertIn(f'{own} private criterion', pdf_text)

    def test_due_only_on_25_after_9_in_london(self):
        self.assertFalse(due(datetime(2026, 4, 25, 7, 59, tzinfo=timezone.utc)))
        self.assertTrue(due(datetime(2026, 4, 25, 8, 0, tzinfo=timezone.utc)))
        self.assertFalse(due(datetime(2026, 4, 26, 8, 0, tzinfo=timezone.utc)))

    def test_subsequent_scheduler_wakes_do_not_rebuild_claimed_reports(self):
        with patch('coach_api.monthly_effectiveness_delivery.claimed_coaches',
                   return_value={'one@example.invalid'}), \
             patch('coach_api.monthly_effectiveness_delivery.load_reviews') as load:
            result = dispatch(now=datetime(2026, 12, 25, 9, 1, tzinfo=timezone.utc),
                sender=lambda **kwargs: (True, None),
                coaches=[{'email': 'one@example.invalid', 'name': 'Coach One'}])
        self.assertEqual(result['alreadyClaimed'], 1)
        load.assert_not_called()

    def test_uncertain_provider_result_is_not_resent_automatically(self):
        now = datetime(2026, 12, 25, 9, 0, tzinfo=timezone.utc)
        sender = lambda **kwargs: (False, 'provider result unknown')
        with patch('coach_api.monthly_effectiveness_delivery.claimed_coaches', return_value=set()), \
             patch('coach_api.monthly_effectiveness_delivery.claim', side_effect=[True, False]), \
             patch('coach_api.monthly_effectiveness_delivery.finish') as finish:
            args = {'now': now, 'sender': sender, 'reviews': [],
                    'coaches': [{'email': 'one@example.invalid', 'name': 'Coach One'}], 'cc': []}
            first = dispatch(**args)
            second = dispatch(**args)
        self.assertEqual(first['uncertain'], 1)
        self.assertEqual(second['alreadyClaimed'], 1)
        finish.assert_called_once_with(now.date().replace(day=1), 'one@example.invalid', False, now)

    def test_graph_transport_adds_cc_without_changing_to_or_attachments(self):
        with patch.object(email_azure, 'mail_config', return_value={'sender': 'sender@example.invalid'}), \
             patch.object(email_azure, 'is_configured', return_value=True), \
             patch.object(email_azure, '_access_token', return_value='fake-token'), \
             patch.object(email_azure.httpx, 'post', return_value=SimpleNamespace(status_code=202)) as post:
            sent, _ = email_azure.send_mail(to='coach@example.invalid', cc=['tina@example.invalid'],
                subject='Test', html_body='<p>Test</p>', attachments=[{'name': 'report.pdf',
                    'content_type': 'application/pdf', 'content': b'%PDF-test'}], redact_logs=True)
        self.assertTrue(sent)
        message = post.call_args.kwargs['json']['message']
        self.assertEqual(message['toRecipients'][0]['emailAddress']['address'], 'coach@example.invalid')
        self.assertEqual(message['ccRecipients'][0]['emailAddress']['address'], 'tina@example.invalid')
        self.assertEqual(message['attachments'][0]['name'], 'report.pdf')
