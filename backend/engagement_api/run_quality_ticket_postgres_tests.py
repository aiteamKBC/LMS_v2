"""Integration checks in a new database on a verified disposable local cluster.

Requires --port and --data-directory. Never loads application database targets.
Creates/drops only its uniquely named lms_quality_* database, not the cluster.
"""
import argparse
from copy import deepcopy
import importlib
import json
import os
from pathlib import Path
import socket
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', required=True, type=int)
    parser.add_argument('--data-directory', required=True, type=Path)
    args = parser.parse_args()
    directory = args.data_directory.resolve(strict=True)
    root = Path(__file__).resolve().parents[2] / '.local-runtime'
    if directory.parent != root or not directory.name.startswith('feedback-quality-pg-'):
        raise RuntimeError('Use a disposable feedback-quality-pg-* cluster under .local-runtime.')

    import psycopg
    from psycopg import sql
    target = dict(host='127.0.0.1', port=args.port, user='quality_test', connect_timeout=5)
    name = 'lms_quality_' + uuid4().hex
    with psycopg.connect(**target, dbname='postgres', autocommit=True) as admin:
        def verify():
            actual = admin.execute("SELECT host(inet_server_addr()),inet_server_port(),current_setting('data_directory')").fetchone()
            if actual[:2] != ('127.0.0.1', args.port) or Path(actual[2]).resolve() != directory:
                raise RuntimeError('The actual server does not match the isolated local cluster.')
        verify()
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        try:
            return run(target, name)
        finally:
            from django.db import connections
            connections.close_all()
            verify()
            admin.execute(sql.SQL('DROP DATABASE {}').format(sql.Identifier(name)))


def run(target, name):
    os.environ.update(DJANGO_SETTINGS_MODULE='config.settings_coaching_recordings_test', CURRICULUM_WARM='0')
    sys.argv = ['manage.py', 'test']
    from django.conf import settings
    config = dict(ENGINE='django.db.backends.postgresql', NAME=name, HOST=target['host'],
                  PORT=target['port'], USER=target['user'], PASSWORD='', CONN_MAX_AGE=0,
                  OPTIONS={'connect_timeout': 5})
    settings.DATABASES = {alias: deepcopy(config) for alias in ('default', 'enrolment', 'assistant_conversations')}
    connect = socket.socket.connect
    import psycopg
    database_connect = psycopg.Connection.connect

    def isolated_database_only(conninfo='', **kwargs):
        params = psycopg.conninfo.conninfo_to_dict(conninfo, **kwargs)
        if (params.get('host') != target['host'] or int(params.get('port', 0)) != target['port']
                or params.get('dbname') != name or params.get('user') != target['user']):
            raise AssertionError('Database connection outside the verified disposable database forbidden.')
        return database_connect(conninfo, **kwargs)

    def local_only(sock, address):
        # Windows asyncio uses an ephemeral loopback socketpair during import.
        # Database connections additionally enforce the exact DB/port above.
        if isinstance(address, tuple) and address[0] in ('127.0.0.1', '::1'):
            return connect(sock, address)
        raise AssertionError('Network outside the verified local test server is forbidden.')

    with patch.object(psycopg.Connection, 'connect', new=staticmethod(isolated_database_only)), \
            patch.object(socket.socket, 'connect', local_only), patch.object(
            socket.socket, 'connect_ex', side_effect=AssertionError('External network forbidden')):
        import django
        django.setup()
        from django.db import connections, transaction, IntegrityError
        from django.test import RequestFactory
        from engagement_api import feedback, quality_ticket_automation as automation, quality_ticket_management as management
        from engagement_api.models import FeedbackForm, FeedbackQualityTicket, FeedbackResponse
        from engagement_api.quality_tickets import quality_ticket_id
        from learner_api import assistant_conversations as portal
        from learner_api import support_tickets
        with connections['default'].cursor() as cursor:
            cursor.execute("SELECT current_database(),host(inet_server_addr()),inet_server_port()")
            assert cursor.fetchone() == (name, '127.0.0.1', target['port'])
            cursor.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema NOT IN ('pg_catalog','information_schema')")
            assert cursor.fetchone()[0] == 0
            cursor.execute('''CREATE SCHEMA "Feedback"; CREATE SCHEMA "Learner";
                CREATE TABLE "Feedback".feedback_responses (id bigserial PRIMARY KEY,learner_id text NOT NULL DEFAULT '',
                    status text NOT NULL DEFAULT 'completed');
                CREATE TABLE "Learner".support_tickets (id uuid PRIMARY KEY,owner_account_id bigint NOT NULL,
                    enrolment_id bigint NOT NULL,data jsonb NOT NULL,created_at timestamptz NOT NULL DEFAULT now());
                CREATE TABLE public.learners (id bigint PRIMARY KEY);
                CREATE TABLE public.conversations (id bigint PRIMARY KEY);
                CREATE TABLE public.tickets (
                    id bigserial PRIMARY KEY,public_id text NOT NULL UNIQUE,
                    learner_id bigint NOT NULL REFERENCES public.learners(id) ON DELETE RESTRICT,
                    conversation_id bigint REFERENCES public.conversations(id) ON DELETE SET NULL,
                    category text NOT NULL,inquiry text NOT NULL,status text NOT NULL DEFAULT 'Open'
                        CHECK (status IN ('Open','Pending','Closed')),
                    assigned_team text NOT NULL DEFAULT 'Unassigned',
                    priority text NOT NULL DEFAULT 'Normal' CHECK (priority IN ('Low','Normal','High','Urgent')),
                    metadata jsonb NOT NULL DEFAULT '{}',created_at timestamptz NOT NULL DEFAULT now(),
                    updated_at timestamptz NOT NULL DEFAULT now(),closed_at timestamptz,
                    technical_subcategory text,subject text NOT NULL DEFAULT '',
                    submitted_for_learner_id bigint REFERENCES public.learners(id) ON DELETE SET NULL,
                    can_show_conversation boolean,can_receive_chat boolean
                );''', params=None)
        migration = importlib.import_module('engagement_api.migrations.0016_feedback_quality_tickets')
        for _ in range(2):
            with connections['default'].schema_editor() as editor:
                migration.install(None, editor)
        sql_path = Path(__file__).resolve().parents[1] / 'sql/2026-11-29_feedback_general_quality_tickets.sql'
        for _ in range(2):
            with connections['assistant_conversations'].cursor() as cursor:
                cursor.execute(sql_path.read_text(encoding='utf-8'), params=None)

        class PostgresQualityTests(unittest.TestCase):
            def setUp(self):
                with connections['default'].cursor() as cursor:
                    cursor.execute('INSERT INTO "Feedback".feedback_responses DEFAULT VALUES RETURNING id')
                    self.response_id = cursor.fetchone()[0]
                self.response = FeedbackResponse(id=self.response_id, learner_id='', learner_name='Synthetic guest',
                    form=FeedbackForm(id=10, title='Synthetic anonymous form', anonymous_responses=True), status='completed')
                self.ticket = dict(id=str(quality_ticket_id(self.response_id)), title='Quality review',
                    description='Anonymous feedback', category='Learning Support', priority='high', anonymous=True)

            def create(self):
                return automation.create_general_ticket(self.response, ticket=self.ticket, actor='Automation')

            def remote(self):
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute("SELECT learner_id,submitted_for_learner_id,conversation_id,status,metadata "
                                   "FROM public.tickets WHERE metadata->>'lms_ticket_id'=%s", [self.ticket['id']])
                    return cursor.fetchone()

            def test_job_constraints_and_submission_rollback(self):
                with self.assertRaises(ValueError):
                    with transaction.atomic():
                        with patch.object(automation, 'process_response') as process:
                            automation.response_saved(FeedbackResponse, self.response, 'default', update_fields={'status'})
                            process.assert_not_called()
                            raise ValueError('Roll back synthetic submission')
                self.assertFalse(FeedbackQualityTicket.objects.filter(response_id=self.response_id).exists())
                FeedbackQualityTicket.objects.create(response_id=self.response_id, ticket_id=quality_ticket_id(self.response_id))
                with self.assertRaises(IntegrityError), transaction.atomic():
                    FeedbackQualityTicket.objects.create(response_id=self.response_id + 100000, ticket_id=uuid4())
                with self.assertRaises(IntegrityError), transaction.atomic():
                    FeedbackQualityTicket.objects.filter(response_id=self.response_id).update(state='invalid')

            def test_general_ticket_has_no_learner_conversation_or_identity(self):
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute('SELECT (SELECT count(*) FROM public.learners),(SELECT count(*) FROM public.conversations)')
                    before = cursor.fetchone()
                self.create()
                learner, submitted_for, conversation, status, metadata = self.remote()
                self.assertEqual((learner, submitted_for, conversation), (None, None, None))
                self.assertEqual(status, 'Open')
                if isinstance(metadata, str):
                    metadata = json.loads(metadata)
                self.assertEqual(metadata['requester_role'], 'anonymous')
                self.assertNotIn('Synthetic guest', json.dumps(metadata))
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute('SELECT (SELECT count(*) FROM public.learners),(SELECT count(*) FROM public.conversations)')
                    self.assertEqual(cursor.fetchone(), before)

            def test_nullable_identity_is_restricted_to_general_quality_records(self):
                self.create()
                for change in ("assigned_team='Other Team'", "can_receive_chat=TRUE", "metadata='{}'::jsonb"):
                    with self.subTest(change=change), self.assertRaises(IntegrityError), transaction.atomic(using='assistant_conversations'):
                        with connections['assistant_conversations'].cursor() as cursor:
                            cursor.execute(f"UPDATE public.tickets SET {change} WHERE metadata->>'lms_ticket_id'=%s", [self.ticket['id']])

            def test_learner_closure_only_changes_the_response_linked_ticket(self):
                learner_id = self.response_id + 10000
                ticket = dict(id=self.ticket['id'], assignedTeam='Quality Team', status='open', timeline=[],
                              _qualityManagement={'notes': [{'body': 'Keep learner follow-up'}]})
                unrelated = {**ticket, 'id': str(uuid4())}
                with connections['default'].cursor() as cursor:
                    cursor.execute('UPDATE "Feedback".feedback_responses SET learner_id=%s WHERE id=%s', [str(learner_id), self.response_id])
                    for data in (ticket, unrelated):
                        cursor.execute('INSERT INTO "Learner".support_tickets (id,owner_account_id,enrolment_id,data) VALUES (%s,7,%s,%s::jsonb)',
                                       [data['id'], learner_id, json.dumps(data)])
                    cursor.execute('INSERT INTO public.learners (id) VALUES (%s)', [learner_id])
                    cursor.execute("INSERT INTO public.tickets (public_id,learner_id,category,inquiry,status,assigned_team,metadata) "
                                   "VALUES (%s,%s,'Learning','Synthetic feedback','Closed','Quality Team',%s::jsonb)",
                                   ['KBC-SYNTHETIC-' + str(self.response_id), learner_id, json.dumps({'lms_ticket_id': ticket['id']})])
                FeedbackQualityTicket.objects.create(response_id=self.response_id, ticket_id=quality_ticket_id(self.response_id),
                                                     state='synced', ticket_data=ticket)
                automation.reconcile_closures()
                with connections['enrolment'].cursor() as cursor:
                    cursor.execute('SELECT data FROM "Learner".support_tickets WHERE id=%s', [ticket['id']])
                    saved = cursor.fetchone()[0]
                    if isinstance(saved, str):
                        saved = json.loads(saved)
                    self.assertEqual(saved['status'], 'closed')
                    self.assertEqual(saved['_qualityManagement']['notes'], [{'body': 'Keep learner follow-up'}])
                    cursor.execute("SELECT data->>'status' FROM \"Learner\".support_tickets WHERE id=%s", [unrelated['id']])
                    self.assertEqual(cursor.fetchone()[0], 'open')

            def test_missing_automation_table_keeps_existing_states_and_management_available(self):
                from engagement_api.quality_ticket_schema import automation_schema_ready
                learner_id = self.response_id + 10000
                self.response.learner_id = str(learner_id)
                ticket = dict(id=self.ticket['id'], assignedTeam='Quality Team', status='open', timeline=[],
                              lastUpdate='2026-11-29T09:00:00Z')
                with connections['default'].cursor() as cursor:
                    cursor.execute('UPDATE "Feedback".feedback_responses SET learner_id=%s WHERE id=%s', [str(learner_id), self.response_id])
                    cursor.execute('INSERT INTO "Learner".support_tickets (id,owner_account_id,enrolment_id,data) VALUES (%s,7,%s,%s::jsonb)',
                                   [ticket['id'], learner_id, json.dumps(ticket)])
                    cursor.execute('INSERT INTO public.learners (id) VALUES (%s)', [learner_id])
                    cursor.execute("INSERT INTO public.tickets (public_id,learner_id,category,inquiry,status,assigned_team,metadata) "
                                   "VALUES (%s,%s,'Learning','Synthetic feedback','Open','Quality Team',%s::jsonb)",
                                   ['KBC-SYNTHETIC-' + str(self.response_id), learner_id, json.dumps({'lms_ticket_id': ticket['id']})])
                    cursor.execute('ALTER TABLE "Feedback".quality_tickets RENAME TO quality_tickets_not_installed')
                try:
                    self.assertFalse(automation_schema_ready())
                    states = management.summaries([{'responseId': self.response_id}])
                    self.assertEqual(states[str(self.response_id)]['status'], 'Open')
                    current = management._read_local(self.response)
                    actor = SimpleNamespace(pk=7, display_name='Synthetic reviewer', email='reviewer@example.test')
                    body = dict(action='status', status='Closed', requestId=str(uuid4()),
                                expectedVersion=states[str(self.response_id)]['version'])
                    result = management.update(self.response, body, actor)
                    self.assertEqual(result['status'], 'Closed')
                    self.assertEqual(current['id'], ticket['id'])
                    retry = dict(action='sync', requestId=str(uuid4()), expectedVersion=result['version'])
                    self.assertEqual(management.update(self.response, retry, actor)['status'], 'Closed')
                    self.assertEqual(management.summaries([{'responseId': self.response_id}])[str(self.response_id)]['status'], 'Closed')
                finally:
                    with connections['default'].cursor() as cursor:
                        cursor.execute('ALTER TABLE "Feedback".quality_tickets_not_installed RENAME TO quality_tickets')
                self.assertTrue(automation_schema_ready())

            def test_closed_ticket_creation_retry_never_duplicates_or_reopens(self):
                self.create()
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute("UPDATE public.tickets SET status='Closed' WHERE metadata->>'lms_ticket_id'=%s", [self.ticket['id']])
                self.create()
                self.assertEqual(self.remote()[3], 'Closed')
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute("SELECT count(*) FROM public.tickets WHERE metadata->>'lms_ticket_id'=%s", [self.ticket['id']])
                    self.assertEqual(cursor.fetchone()[0], 1)

            def test_durable_job_retries_actual_portal_insert(self):
                FeedbackQualityTicket.objects.create(response_id=self.response_id, ticket_id=quality_ticket_id(self.response_id))
                with patch.object(automation.FeedbackResponse.objects, 'using') as responses, \
                        patch.object(feedback, '_feedback_response_score', return_value=60), \
                        patch.object(portal, 'record_general_quality_ticket', side_effect=portal.AssistantConversationSyncError('Synthetic outage')):
                    responses.return_value.select_related.return_value.get.return_value = self.response
                    self.assertEqual(automation.process_response(self.response_id), 'failed')
                with patch.object(automation.FeedbackResponse.objects, 'using') as responses, \
                        patch.object(feedback, '_feedback_response_score', return_value=60):
                    responses.return_value.select_related.return_value.get.return_value = self.response
                    self.assertEqual(automation.process_response(self.response_id), 'synced')
                self.assertEqual(self.remote()[3], 'Open')
                self.assertEqual(FeedbackQualityTicket.objects.get(response_id=self.response_id).attempts, 2)

            def test_external_closure_is_persisted_and_keeps_staff_notes(self):
                ticket = self.create()
                ticket['_qualityManagement'] = {'notes': [{'body': 'Synthetic staff note'}]}
                ticket['assignedTo'] = 'Synthetic reviewer'
                management._save_local(ticket)
                with connections['assistant_conversations'].cursor() as cursor:
                    cursor.execute("UPDATE public.tickets SET status='Closed',closed_at=now(),updated_at=now() "
                                   "WHERE metadata->>'lms_ticket_id'=%s", [self.ticket['id']])
                automation.reconcile_closures()
                saved = FeedbackQualityTicket.objects.get(response_id=self.response_id).ticket_data
                self.assertEqual(saved['status'], 'closed')
                self.assertEqual(saved['assignedTo'], 'Synthetic reviewer')
                self.assertEqual(saved['_qualityManagement']['notes'], [{'body': 'Synthetic staff note'}])

            def test_feedbacks_closure_commits_to_both_stores(self):
                ticket = self.create()
                remote = management._portal_rows([ticket['id']])[ticket['id']]
                body = dict(action='status', status='Closed', requestId=str(uuid4()),
                            expectedVersion=management._summary(ticket, remote)['version'])
                actor = SimpleNamespace(pk=7, display_name='Synthetic reviewer', email='reviewer@example.test')
                result = management.update(self.response, body, actor)
                self.assertEqual(self.remote()[3], 'Closed')
                self.assertEqual(FeedbackQualityTicket.objects.get(response_id=self.response_id).ticket_data['status'], 'closed')
                self.assertEqual(result['status'], 'Closed')
                self.assertFalse(result['syncPending'])

            def test_neutral_submission_wakes_creation_only_after_commit(self):
                from engagement_api import quality_ticket_runtime as runtime
                with patch.object(runtime, 'wake_worker', side_effect=lambda: automation.process_response(self.response_id)) as wake, \
                        patch.object(automation.FeedbackResponse.objects, 'using') as responses, \
                        patch.object(feedback, '_feedback_response_score', return_value=60):
                    responses.return_value.select_related.return_value.get.return_value = self.response
                    with transaction.atomic():
                        automation.response_saved(FeedbackResponse, self.response, 'default', update_fields={'status'})
                        self.assertEqual(FeedbackQualityTicket.objects.get(response_id=self.response_id).state, 'pending')
                        self.assertIsNone(self.remote())
                        wake.assert_not_called()
                    wake.assert_called_once()
                self.assertEqual(FeedbackQualityTicket.objects.get(response_id=self.response_id).state, 'synced')
                self.assertEqual(self.remote()[3], 'Open')
                states = management.summaries([{'responseId': self.response_id}])
                self.assertEqual(states[str(self.response_id)]['status'], 'Open')
                self.assertFalse(states[str(self.response_id)]['syncPending'])

            def test_feedback_status_cycle_keeps_pending_open_and_closed_in_both_stores(self):
                ticket = self.create()
                actor = SimpleNamespace(pk=7, display_name='Synthetic reviewer')
                for status in ('Closed', 'Pending', 'Open'):
                    with self.subTest(status=status):
                        ticket = management._read_local(self.response)
                        remote = management._portal_rows([ticket['id']])[ticket['id']]
                        body = dict(action='status', status=status, requestId=str(uuid4()),
                                    expectedVersion=management._summary(ticket, remote)['version'])
                        result = management.update(self.response, body, actor)
                        self.assertEqual(self.remote()[3], status)
                        self.assertEqual(management._read_local(self.response)['status'], status.lower())
                        self.assertFalse(result['syncPending'])
                        with connections['assistant_conversations'].cursor() as cursor:
                            cursor.execute("SELECT closed_at IS NOT NULL FROM public.tickets WHERE metadata->>'lms_ticket_id'=%s", [ticket['id']])
                            self.assertEqual(cursor.fetchone()[0], status == 'Closed')

            def test_support_desk_closure_is_read_closed_in_feedbacks_and_support(self):
                learner_id = self.response_id + 20000
                self.response.learner_id = str(learner_id)
                ticket = dict(id=self.ticket['id'], assignedTeam='Quality Team', status='open',
                              lastUpdate='2026-12-01T09:00:00Z', timeline=[], replies=[{'body': 'Keep reply'}],
                              assignedTo='Synthetic reviewer', _qualityManagement={'notes': [{'body': 'Keep private note'}]})
                with connections['default'].cursor() as cursor:
                    cursor.execute('UPDATE "Feedback".feedback_responses SET learner_id=%s WHERE id=%s', [str(learner_id), self.response_id])
                    cursor.execute('INSERT INTO "Learner".support_tickets (id,owner_account_id,enrolment_id,data) VALUES (%s,7,%s,%s::jsonb)',
                                   [ticket['id'], learner_id, json.dumps(ticket)])
                    cursor.execute('INSERT INTO public.learners (id) VALUES (%s)', [learner_id])
                    cursor.execute("INSERT INTO public.tickets (public_id,learner_id,category,inquiry,status,assigned_team,metadata) "
                                   "VALUES (%s,%s,'Learning','Synthetic feedback','Pending','Quality Team',%s::jsonb)",
                                   ['KBC-SYNTHETIC-' + str(self.response_id), learner_id, json.dumps({'lms_ticket_id': ticket['id']})])
                actor = SimpleNamespace(pk=7, display_name='Synthetic support')
                request = RequestFactory().post('/support/queue/')
                support_tickets.detail(request, actor, dict(action='status', status='closed', expectedStatus='open'),
                                       ticket['id'], staff=True)
                self.assertEqual(self.remote()[3], 'Closed')
                states = management.summaries([{'responseId': self.response_id}])
                self.assertEqual(states[str(self.response_id)]['status'], 'Closed')
                local = management._read_local(self.response)
                self.assertEqual(local['status'], 'closed')
                self.assertEqual(local['_qualityManagement']['notes'], ticket['_qualityManagement']['notes'])
                self.assertEqual(local['assignedTo'], ticket['assignedTo'])
                self.assertEqual(local['replies'], ticket['replies'])
                learner = SimpleNamespace(pk=7)
                result = support_tickets.detail(RequestFactory().get('/support/tickets/'), learner, {}, ticket['id'], staff=False)
                self.assertEqual(result['ticket']['status'], 'closed')
                queue = support_tickets.collection(RequestFactory().get('/support/queue/'), actor, {}, staff=True)
                self.assertEqual(next(item for item in queue['tickets'] if item['id'] == ticket['id'])['status'], 'closed')

            def test_support_remote_commit_survives_local_failure_and_reconciles_once(self):
                learner_id = self.response_id + 30000
                self.response.learner_id = str(learner_id)
                ticket = dict(id=self.ticket['id'], assignedTeam='Quality Team', status='open',
                              lastUpdate='2026-12-01T09:00:00Z', timeline=[], replies=[])
                with connections['default'].cursor() as cursor:
                    cursor.execute('UPDATE "Feedback".feedback_responses SET learner_id=%s WHERE id=%s', [str(learner_id), self.response_id])
                    cursor.execute('INSERT INTO "Learner".support_tickets (id,owner_account_id,enrolment_id,data) VALUES (%s,7,%s,%s::jsonb)',
                                   [ticket['id'], learner_id, json.dumps(ticket)])
                    cursor.execute('INSERT INTO public.learners (id) VALUES (%s)', [learner_id])
                    cursor.execute("INSERT INTO public.tickets (public_id,learner_id,category,inquiry,status,assigned_team,metadata) "
                                   "VALUES (%s,%s,'Learning','Synthetic feedback','Open','Quality Team',%s::jsonb)",
                                   ['KBC-SYNTHETIC-' + str(self.response_id), learner_id, json.dumps({'lms_ticket_id': ticket['id']})])
                from engagement_api.quality_tickets import sync_support_closure
                with self.assertRaises(ValueError):
                    with transaction.atomic(using='enrolment'):
                        with connections['enrolment'].cursor() as cursor:
                            cursor.execute('SELECT id FROM "Learner".support_tickets WHERE id=%s FOR UPDATE', [ticket['id']])
                        self.assertTrue(sync_support_closure(ticket, learner_id=learner_id))
                        raise ValueError('Synthetic local rollback after remote closure')
                self.assertEqual(self.remote()[3], 'Closed')
                self.assertEqual(management._read_local(self.response)['status'], 'open')
                automation.reconcile_all()
                saved = management._read_local(self.response)
                self.assertEqual(saved['status'], 'closed')
                self.assertEqual(len(saved['timeline']), 1)
                automation.reconcile_all()
                self.assertEqual(len(management._read_local(self.response)['timeline']), 1)

        print('Verified new local database; synthetic fixtures only; external network forbidden.', flush=True)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(PostgresQualityTests)
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1


if __name__ == '__main__':
    sys.exit(main())
