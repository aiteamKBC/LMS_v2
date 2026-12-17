"""Run real certificate/weekly readers on the pinned Development DB, read-only.

No issuance endpoint, repair helper, external HTTP, or persistent cache is used.
Print identifiers and completion facts only, never learner personal details.
"""
import argparse
from collections import Counter
from contextlib import ExitStack
import json
from pathlib import Path
import re
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(action=None):
    if action is None:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('--enrolment-id', type=int, required=True)
        parser.add_argument('--kind', choices=('commercial', 'apprenticeship'), required=True)
        parser.add_argument('--module', required=True)
        parser.add_argument('--week', required=True)
        parser.add_argument('--details', action='store_true')
        parser.add_argument('--compare-tab', action='store_true')
        args = parser.parse_args()
    from django.db.backends.base.base import BaseDatabaseWrapper
    original = BaseDatabaseWrapper.ensure_connection
    with patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=RuntimeError('Bootstrap database access denied')):
        from config import settings as actual
        from django.apps import AppConfig
        from django.conf import settings
        host = 'ep-odd-grass-ab4t9q2o.eu-west-2.aws.neon.tech'
        for alias in ('default', 'enrolment'):
            db = actual.DATABASES[alias]
            assert db['HOST'] in (host, host.replace('.eu-', '-pooler.eu-'))
            assert db['NAME'] == 'neondb' and db['ENGINE'] == 'django.db.backends.postgresql'
        config = {key: getattr(actual, key) for key in dir(actual) if key.isupper()}
        db = dict(actual.DATABASES['enrolment'])
        db.update(HOST=host, CONN_MAX_AGE=0)
        db['OPTIONS'] = {'sslmode': 'require', 'connect_timeout': 15,
                         'application_name': 'weekly_certificate_readonly_audit',
                         'options': '-c default_transaction_read_only=on -c statement_timeout=60000'}
        config['DATABASES'] = {'default': dict(db), 'enrolment': dict(db)}
        config['CACHES'] = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
        settings.configure(**config)
        apps = [AppConfig.create(name) for name in settings.INSTALLED_APPS]
        for app in apps:
            app.ready = lambda: None
        settings.INSTALLED_APPS = apps
        import django
        django.setup()

    def guarded(self):
        db = self.settings_dict
        assert self.alias in ('default', 'enrolment') and db['HOST'] == host and db['NAME'] == 'neondb'
        assert 'default_transaction_read_only=on' in db['OPTIONS']['options']
        return original(self)

    import requests
    import urllib.request
    with patch.object(BaseDatabaseWrapper, 'ensure_connection', guarded), \
         patch.object(requests.sessions.Session, 'request', side_effect=RuntimeError('HTTP denied')), \
         patch.object(urllib.request, 'urlopen', side_effect=RuntimeError('HTTP denied')):
        from django.db import connections
        for alias in ('default', 'enrolment'):
            with connections[alias].cursor() as cursor:
                cursor.execute("SELECT current_database(),current_setting('neon.branch_id'),current_setting('transaction_read_only')")
                assert cursor.fetchone() == ('neondb', 'br-raspy-sky-abvs8lq9', 'on')
        if action is not None:
            try:
                return action(connections)
            finally:
                connections.close_all()
        from learner_api import certificates, weekly_certificate
        from django.test import RequestFactory
        from types import SimpleNamespace
        from curriculum_api.web_week_points import read_configurations
        from learner_api.activity_requirements import has_required_hours
        print('Read-only database identity verified.', flush=True)
        ref = f'week:{args.module}:{args.week}'
        def audit():
            with connections['enrolment'].cursor() as cursor:
                owner = certificates._canonical_certificate_owner(cursor, args.kind, args.enrolment_id)
                issued = certificates._issued_certificate(cursor, args.kind, owner, module_ref=ref)
            captured = []
            reader = weekly_certificate.read_dashboard_weekly
            def capture(*positional, **keywords):
                try:
                    payload = reader(*positional, **keywords)
                except Exception as error:
                    print('Weekly reader failed:', type(error).__name__, str(error).splitlines()[0], flush=True)
                    raise
                captured.append(payload)
                return payload
            request = RequestFactory().get('/learner_api/certificates/status/')
            request.login_account = SimpleNamespace(role='learner', subject_id=args.enrolment_id)
            relations = set()
            def track(execute, statement, params, many, context):
                relations.update(re.findall(r'\b(?:FROM|JOIN)\s+((?:"[^"]+"|\w+)\.(?:"[^"]+"|\w+))', statement, re.I))
                try:
                    return execute(statement, params, many, context)
                except Exception as error:
                    # Do not print SQL parameters, certificate artwork, or identities.
                    print('Read query failed:', type(error).__name__, str(error).splitlines()[0], flush=True)
                    raise
            # The real GET executes its ownership check and eligibility calculation.
            # Capture its real weekly read solely to avoid repeating expensive SQL.
            with ExitStack() as tracing:
                for alias in ('default', 'enrolment'):
                    tracing.enter_context(connections[alias].execute_wrapper(track))
                tracing.enter_context(patch.object(weekly_certificate, 'read_dashboard_weekly', side_effect=capture))
                response = certificates.learner_module_certificate_status(request, kind=args.kind,
                    pk=args.enrolment_id, module_ref=ref)
            data = json.loads(response.content)
            if response.status_code != 200 or not data.get('eligibility'):
                raise RuntimeError(f'Certificate GET failed: HTTP {response.status_code}')
            eligibility = data['eligibility']
            payload = captured[0]
            config = read_configurations({args.week}).get(args.week, {'points': []})
            point_titles = {cid: point['title'] for point in config['points'] for cid in point['componentIds']}
            activities = [{key: row.get(key) for key in ('id', 'type', 'status', 'isQuiz', 'quizId', 'expectedHours', 'liveSessionLearning')}
                          | {'point': point_titles.get(row['id'])} for row in payload['selectedWeek']['activities']]
            result = {key: value for key, value in eligibility.items() if key != 'learner'}
            old_containers = {'live & overview', "week's case study", 'weekly case study', 'other assigned activities'}
            previous = [row for row in activities if row['point'] is not None
                and row['point'].strip().lower().replace('\u2019', "'") not in old_containers
                and has_required_hours(row['expectedHours'])]
            tab = None
            if args.compare_tab:
                with connections['enrolment'].cursor() as cursor:
                    template = certificates._template_dict(certificates._published_template(cursor, summary=True))
                from learner_api.journal_sources import learner_journal_reads
                with learner_journal_reads():
                    tab = certificates._module_eligibility(args.kind, args.enrolment_id, f'current:{args.module}', template)
                tab.pop('learner', None)
            print(json.dumps({'branch': 'br-raspy-sky-abvs8lq9', 'readOnly': True,
                'learnerId': owner, 'enrolmentId': args.enrolment_id, 'existingCertificate': bool(issued),
                'httpStatus': response.status_code, 'eligibility': result,
                'previousCounts': {'done': sum(row['status'] == 'completed' for row in previous), 'total': len(previous)},
                'previousBlockers': [row['id'] for row in previous if row['status'] != 'completed'],
                'weeklyReadRelations': sorted(relations),
                **({'tabModuleEligibility': tab} if args.compare_tab else {}),
                **({'activities': activities} if args.details else {}),
                'statuses': dict(Counter(row['status'] for row in activities))}, default=str, indent=2))
        audit()
        connections.close_all()


if __name__ == '__main__':
    main()
