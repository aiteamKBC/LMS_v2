"""Focused read-only Development acceptance audit. Never runs via manage.py.

Credentials stay in memory. Every database session is restricted to the verified
Dev branch with PostgreSQL default_transaction_read_only. HTTP/provider calls,
application startup hooks and shared caches are disabled in this audit process.
Canonical service implementations/calculations are unchanged.
"""
import hashlib
import importlib
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
import traceback
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from urllib.parse import urlsplit, unquote
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
OUT = ROOT / 'docs/frontend-features/studio-ai/final-acceptance'
ENV_HOST = 'ep-odd-grass-ab4t9q2o-pooler.eu-west-2.aws.neon.tech'
HOST = ENV_HOST.replace('-pooler', '')
BRANCH = 'br-raspy-sky-abvs8lq9'


def setup():
    lines = (ROOT / 'backend/.env').read_text(encoding='utf-8-sig').splitlines()
    value = next(line.split('=', 1)[1].strip().strip('\"\'') for line in lines if line.startswith('NEW_ENDPOINT_URL='))
    url = urlsplit(value)
    assert url.hostname == ENV_HOST and url.path == '/neondb', 'Unverified database target'
    from django.apps import AppConfig
    from django.conf import settings
    import config.settings as configured
    values = {key: getattr(configured, key) for key in dir(configured) if key.isupper()}
    apps = ['quiz_api', 'coach_api', 'learner_api', 'audit_api', 'manual_audit_api', 'curriculum_api',
        'engagement_api', 'enrolment_api', 'progress_reviews_api', 'knowledge_base', 'mobile_comms',
        'studio_community', 'integrations', 'read_models', 'mcp_api', 'login', 'qms_api']
    values['INSTALLED_APPS'] = ['django.contrib.admin.apps.SimpleAdminConfig', 'django.contrib.auth',
        'django.contrib.contenttypes', 'django.contrib.sessions'] + [AppConfig(name, importlib.import_module(name)) for name in apps]
    db = dict(ENGINE='django.db.backends.postgresql', NAME='neondb', HOST=HOST, PORT='5432',
        USER=unquote(url.username), PASSWORD=unquote(url.password), CONN_MAX_AGE=0,
        OPTIONS=dict(sslmode='require', connect_timeout=15,
            options='-c default_transaction_read_only=on -c statement_timeout=20000 -c lock_timeout=3000'))
    # Keep configured aliases only when they already point to this Dev database.
    values['DATABASES'] = {alias: (dict(db) if alias in ('default', 'enrolment') or (
        config.get('HOST') in (HOST, ENV_HOST) and config.get('NAME') == 'neondb')
        else {'ENGINE': 'django.db.backends.dummy'}) for alias, config in values['DATABASES'].items()}
    values['DATABASES'].update(default=dict(db), enrolment=dict(db))
    values['CACHES'] = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    values['EMAIL_BACKEND'] = 'django.core.mail.backends.locmem.EmailBackend'
    values['CURRICULUM_ALLOW_RUNTIME_SCHEMA_BOOTSTRAP'] = False
    values['DEBUG'] = False
    values['LOGGING_CONFIG'] = None
    settings.configure(**values)
    logging.disable(logging.CRITICAL)
    import django
    django.setup()
    from learner_api.pg_json_compat import register_json_text_loaders
    register_json_text_loaders()
    from django.db import connections
    verified = []
    for alias in ('default', 'enrolment'):
        with connections[alias].cursor() as cursor:
            cursor.execute("SELECT current_database(),current_setting('neon.branch_id'),current_setting('transaction_read_only')")
            actual = cursor.fetchone()
            assert actual == ('neondb', BRANCH, 'on'), 'Database guard failed'
            verified.append(dict(alias=alias, database=actual[0], branch=actual[1], readOnly=actual[2]))
    return verified


@contextmanager
def safety():
    import requests
    import httpx
    import urllib.request
    import http.client
    from django.db.backends.base.base import BaseDatabaseWrapper
    ensure = BaseDatabaseWrapper.ensure_connection
    def guarded(db):
        config = db.settings_dict
        assert config['HOST'] == HOST and config['NAME'] == 'neondb', 'Database alias outside verified Dev'
        assert 'default_transaction_read_only=on' in config['OPTIONS'].get('options', ''), 'Read-only session required'
        return ensure(db)
    with ExitStack() as stack:
        stack.enter_context(patch.object(BaseDatabaseWrapper, 'ensure_connection', guarded))
        for obj, method in [(requests.sessions.Session, 'request'), (httpx.Client, 'send'),
            (httpx.AsyncClient, 'send'), (urllib.request, 'urlopen'), (http.client.HTTPConnection, 'connect')]:
            stack.enter_context(patch.object(obj, method, side_effect=RuntimeError('External HTTP blocked by audit')))
        yield


@contextmanager
def measured():
    from django.db import connections
    result = dict(queries=0, databaseMs=0, repeatedExactQueries=0, shapes={}, queryErrors=[])
    seen = set()
    started = time.perf_counter()
    def execute(next_execute, sql, params, many, context):
        statement = str(sql).strip()
        # Database enforcement remains the authoritative protection. This gate
        # additionally prevents accidental writes/DDL from reaching PostgreSQL.
        clean = re.sub(r"'(?:''|[^'])*'", "'?'", statement)
        if not re.match(r'^(SELECT|WITH|SHOW|SET|BEGIN|COMMIT|ROLLBACK|SAVEPOINT|RELEASE)\b', clean, re.I) or re.search(r'\b(?:INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|CREATE|ALTER|DROP|TRUNCATE|READ\s+WRITE|FOR\s+UPDATE)\b', clean, re.I):
            raise RuntimeError('Non-read-only statement blocked by audit')
        if result['queries'] >= 700 or time.perf_counter() - started > 120:
            raise RuntimeError('Per-scenario audit budget exceeded')
        key = hashlib.sha256(statement.encode()).hexdigest()[:12]
        exact = hashlib.sha256((statement + repr(params)).encode()).digest()
        if exact in seen: result['repeatedExactQueries'] += 1
        seen.add(exact)
        item = result['shapes'].setdefault(key, dict(count=0, databaseMs=0,
            caller=next((f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}' for frame in reversed(traceback.extract_stack())
                if str(ROOT / 'backend') in frame.filename and Path(frame.filename).name != Path(__file__).name), 'django')))
        before = time.perf_counter()
        try:
            return next_execute(sql, params, many, context)
        except Exception as error:
            result['queryErrors'].append(error_metadata(error))
            raise
        finally:
            elapsed = (time.perf_counter() - before) * 1000
            result['queries'] += 1; result['databaseMs'] += elapsed
            item['count'] += 1; item['databaseMs'] += elapsed
    with ExitStack() as stack:
        for connection in connections.all(): stack.enter_context(connection.execute_wrapper(execute))
        try:
            yield result
        finally:
            result['elapsedMs'] = round((time.perf_counter() - started) * 1000, 2)
            result['databaseMs'] = round(result['databaseMs'], 2)
            result['topQueries'] = sorted(result.pop('shapes').values(), key=lambda v: -v['databaseMs'])[:6]
            for row in result['topQueries']: row['databaseMs'] = round(row['databaseMs'], 2)


def error_metadata(error):
    cause = error
    state = None
    while cause is not None:
        state = getattr(cause, 'sqlstate', None) or state
        cause = getattr(cause, '__cause__', None)
    return dict(type=type(error).__name__, code=getattr(error, 'code', None), sqlstate=state,
        attribute=getattr(error, 'name', None),
        location=[f'{Path(f.filename).name}:{f.lineno}:{f.name}' for f in traceback.extract_tb(error.__traceback__)[-5:]])


def candidates():
    from django.db import connections
    with connections['enrolment'].cursor() as cur:
        cur.execute('''SELECT l.enrolment_id,l.learner_type FROM "Learner".learners l
            JOIN enrolment."Created_users" u ON u.id=l.enrolment_id
            WHERE l.learner_type IN ('commercial','apprenticeship')
              AND lower(btrim(l.email))=lower(btrim(u."Email"))
              AND EXISTS(SELECT 1 FROM "Learner".learner_training_plan_modules p WHERE p.learner_id=l.id)
            ORDER BY l.learner_type,
              (SELECT count(*) FROM "Learner".learner_training_plan_modules p JOIN curriculum.modules m
                 ON m.module_catalogue_id=p.curriculum_module_id WHERE p.learner_id=l.id
                 AND (m.title ILIKE '%%Risk Management%%' OR m.title ILIKE '%%Stakeholder%%')) DESC,l.id''')
        rows = cur.fetchall()
    return [next((row for row in rows if row[1] == kind), None) for kind in ('commercial', 'apprenticeship')]


@contextmanager
def observe_canonical():
    """Transparent observation: every original reader executes against Dev.

    No return values or calculations are substituted. These captures are the
    actual contracts also consumed by the existing LMS screens.
    """
    from learner_api import canonical_learning, monthly_logs, dashboard_training, certificates, training_plan_dashboard
    from learner_api.studio_ai import context
    from coach_api.caseload.application import metrics as coach_metrics
    targets = [('metrics', canonical_learning, 'metrics'), ('monthly', monthly_logs, 'summary_data'),
        ('week', context, 'read_dashboard_weekly'), ('module', dashboard_training, 'read_module_request'),
        ('certificate', certificates, '_module_eligibility'), ('template', certificates, '_template_dict'),
        ('meetings', training_plan_dashboard, 'plan_reviews'), ('kpi', coach_metrics, 'apply_otjh_to_date_metrics'),
        ('display_modules', dashboard_training, 'display_modules')]
    observed, originals = {}, []
    try:
        for key, module, name in targets:
            original = getattr(module, name)
            def observed_reader(*args, _key=key, _original=original, **kwargs):
                value = _original(*args, **kwargs)
                observed[_key] = value
                return value
            originals.append((module, name, original))
            setattr(module, name, observed_reader)
        yield observed
    finally:
        for module, name, original in originals: setattr(module, name, original)


def compare(scenario, observed, events):
    from learner_api.studio_ai.intelligence import value, label
    text = events[0]['text']
    checks = {}
    if scenario in ('metrics', 'ksb'):
        data = observed['metrics']
        if scenario == 'metrics':
            p, h = data['programme'], data['otjh']
            checks.update(progress=f"{value(p['completed'])} of {value(p['total'])} ({value(p['percent'], '%')})" in text,
                actual=f"(accepted): {value(h.get('completed_actual', h.get('actual')))}." in text,
                planned=f"Planned programme hours: {value(h.get('planned'))}." in text)
            kpi = observed['kpi']
            checks.update(target=f"Target to date: {value(kpi.get('otjhTargetAsOfToday'))} hours" in text,
                variance=f"Variance: {value(kpi.get('otjhDeltaHours'))} hours" in text,
                targetProgress=f"Progress against that target: {value(kpi.get('otjhProgressAsOfToday'), '%')}" in text,
                rag=f"Status: {label(kpi.get('otjhRagStatus'))}." in text)
        else:
            k = data['ksb']
            checks['ksb'] = f"{value(k['completed'])} of {value(k['total'])} ({value(k['percent'], '%')})" in text
            checks['codes'] = all(f"{row['code']}: {value(row['completed'])}/{value(row['total'])} ({value(row['percent'], '%')})" in text for row in k.get('codes', [])[:8])
    elif scenario == 'monthly':
        month = next(row for row in observed['monthly']['months'] if f"For {row['month']}" in text)
        for key, prefix in [('training_plan_target', 'target is '), ('planned_hours','planned activity hours: '),
            ('total_actual_hours','Recorded actual hours: '), ('actual_hours','accepted: '),
            ('not_accepted_hours','not accepted: '), ('submitted_hours','Submitted for review: '), ('verification_hours','awaiting verification: ')]:
            checks[key] = prefix + value(month.get(key)) in text
        checks['status'] = 'Monthly Log: ' + label(month['status']) in text
    elif scenario == 'week':
        plan = observed['week']; selected = plan['selectedWeek']
        week = next(row for row in plan['weeks'] if row['id'] == selected['weekId'])
        checks['week_progress'] = f"{value(week['completedActivities'])}/{value(week['totalActivities'])} activities ({value(week['progress'], '%')})" in text
        rows = [row for row in selected['activities'] if not (row.get('studio') or {}).get('navigationOnly')]
        checks['activities'] = all(f"{row['title'][:240]}: {label(row['status'])}" in text for row in rows[:8])
    elif scenario == 'module':
        response = observed['module']; data = json.loads(response.content)
        checks['module_progress'] = response.status_code == 200 and f"{value(data['done'])} of {value(data['activityCount'])} activities complete ({value(data['progress'], '%')})" in text
        checks['module_hours'] = f"Accepted actual hours: {value(data.get('actual'))}." in text
    elif scenario == 'certificate':
        if observed.get('template') is None:
            checks['unavailable_template'] = 'No published weekly certificate template' in text
        else:
            data = observed['certificate']
            checks['eligibility'] = (': eligible' if data['eligible'] else ': not yet eligible') in text
            checks['requirements'] = all(str(v)[:240] in text for v in data['missing'])
            checks['progress'] = f"{value(data['trackableDone'])}/{value(data['trackableTotal'])}; progress: {value(data['progressPercent'], '%')}" in text
    elif scenario in ('meetings','reviews'):
        rows = observed['meetings']
        checks['meeting_status'] = all(label(row.get('status')) in text for row in rows[:5]) if rows else 'No coaching meeting or Progress Review was found' in text
        checks['meeting_dates'] = all(str(row.get('scheduledDate') or row.get('targetDate') or row.get('date') or 'date unavailable') in text for row in rows[:5])
        checks['meeting_times'] = all(str(row.get('scheduledTime') or '') in text for row in rows[:5])
    return checks


def run():
    from django.test import RequestFactory
    from django.db import connections
    from learner_api import canonical_learning as canonical
    from learner_api.journal_sources import learner_journal_reads
    from learner_api.learner_detail import SOURCE_MODELS
    from learner_api.dashboard_weekly import read_dashboard_weekly, WEEKLY_SOURCE_FIELDS
    from learner_api.studio_ai import intelligence, context
    results = dict(mode='Real Neon Development, real canonical service implementations, read-only',
        database=setup_guard, providerRequests=0, cases=[], discovery=[])
    selected = candidates()
    for index, candidate in enumerate(selected):
        if candidate is None:
            results['discovery'].append(dict(learner='C1' if index == 0 else 'A1', status='NOT VERIFIED')); continue
        pk, kind = candidate
        alias = 'C1' if kind == 'commercial' else 'A1'
        if '--commercial-only' in sys.argv and alias != 'C1': continue
        owner = canonical.require_profile(pk)
        account = SimpleNamespace(id=-pk, role='learner', subject_id=pk, subject_type='learner',
            is_active=True, email=owner['email'])
        request = RequestFactory().get('/studio-audit/')
        request.login_account = account
        selection = None
        try:
            with measured() as timing, learner_journal_reads():
                source = SOURCE_MODELS[kind].all_learners.only(*WEEKLY_SOURCE_FIELDS).get(pk=pk)
                plan = read_dashboard_weekly(source, pk, module_navigation=True, home_projection=True)
                if plan.get('selectedWeek'):
                    week = next(w for w in plan['weeks'] if w['id'] == plan['selectedWeek']['weekId'])
                    selection = dict(moduleId=week['moduleId'], weekId=week['id'])
            results['discovery'].append(dict(learner=alias, kind=kind, status='PASS', assignedModules=len(plan['modules']),
                selectedWeek=bool(selection), timing=timing))
        except Exception as error:
            results['discovery'].append(dict(learner=alias, kind=kind, status='FAIL', error=error_metadata(error), timing=timing))
        # No PII, raw documents or learner identifiers are written into evidence.
        redact = [str(v) for k, v in owner.items() if k in ('name','email','coach_name','coach_email') and v]
        def safe_text(text):
            for private in redact: text = text.replace(private, '[redacted]')
            return re.sub(r'\b[^\s@]+@[^\s@]+\.[^\s@]+\b', '[redacted]', text)
        for scenario, prompt in [('metrics','What are my progress, actual and planned hours, target and variance?'),
                ('ksb','What is my KSB achievement?'), ('monthly','What are my monthly hours and Monthly Log status?'),
                ('week','Which activities are completed and incomplete?'), ('module','What is my module completion?'),
                ('certificate','Am I eligible for my weekly certificate?'), ('meetings','What is my MCM status?'),
                ('reviews','What is my Progress Review status?')]:
            focused = next((arg.split('=',1)[1].split(',') for arg in sys.argv if arg.startswith('--scenarios=')), None)
            if focused and scenario not in focused: continue
            if '--module-only' in sys.argv and scenario != 'module': continue
            case = dict(learner=alias, kind=kind, scenario=scenario)
            try:
                with measured() as timing, observe_canonical() as observed:
                    events = intelligence.answer(request, account, kind, pk, selection, [dict(role='user', content=prompt)])
                parity = compare(scenario, observed, events)
                case.update(status='PASS' if parity and all(parity.values()) else 'FAIL', parity=parity, timing=timing, response=safe_text(events[0]['text']),
                    agentMetrics=events[-1]['metrics'])
            except Exception as error:
                case.update(status='FAIL', error=error_metadata(error), timing=timing)
                if 'observed' in locals() and 'module' in observed:
                    case['canonicalHttpStatus'] = observed['module'].status_code
                    # Endpoint errors are fixed application strings. Persist only
                    # the class of failure, never arbitrary SQL exception text.
                    case['canonicalFailedToo'] = observed['module'].status_code != 200
                    case['canonicalDisplayedModules'] = [dict(id=row['id'],moduleId=row['moduleId']) for row in observed.get('display_modules', [])]
            results['cases'].append(case)
            OUT.mkdir(parents=True, exist_ok=True)
            filename = 'focused-retest.json' if focused else 'module-investigation.json' if '--module-only' in sys.argv else 'database-audit.json'
            (OUT/filename).write_text(json.dumps(results, indent=2, default=str), encoding='utf-8')
            print(json.dumps({key: case[key] for key in ('learner','scenario','status','timing','error') if key in case}), flush=True)
    connections.close_all()


if __name__ == '__main__':
    # HTTP guards precede settings import and Django setup. No server is started.
    try:
        with safety():
            setup_guard = setup()
            print(json.dumps({'verifiedDevelopment':setup_guard}), flush=True)
            run()
    except Exception as error:
        print(json.dumps({'auditFailure':error_metadata(error)}), flush=True)
        raise SystemExit(1)
