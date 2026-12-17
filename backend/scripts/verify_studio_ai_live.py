"""Opt-in, bounded live verification. Synthetic identity/context; all DB access denied.

Run from repository root, then run frontend/scripts/studio-ai-live.mjs.
Only STUDIO_AI_API_KEY/MODEL are read from backend/.env (first declaration,
process environment wins, matching config.settings). No deployment settings loaded.
Loopback server exits on Ctrl+C. No provider calls until browser POSTs arrive.
"""
import asyncio
import importlib
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
for line in (ROOT / 'backend/.env').read_text().splitlines():
    line = line.strip()
    if line and not line.startswith('#') and '=' in line:
        key, value = line.split('=', 1)
        if key.strip() in ('STUDIO_AI_API_KEY', 'STUDIO_AI_MODEL'):
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
assert os.environ.get('STUDIO_AI_API_KEY'), 'Studio AI key is missing'
assert os.environ.get('STUDIO_AI_MODEL'), 'Studio AI model is missing'

from django.apps import AppConfig
from django.conf import settings
from django.db.backends.base.base import BaseDatabaseWrapper
apps = ['quiz_api', 'coach_api', 'learner_api', 'audit_api', 'manual_audit_api',
    'curriculum_api', 'engagement_api', 'enrolment_api', 'progress_reviews_api',
    'knowledge_base', 'mobile_comms', 'studio_community', 'integrations',
    'read_models', 'mcp_api', 'login', 'qms_api']
settings.configure(SECRET_KEY='synthetic-live-verification-only', USE_TZ=True,
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
    INSTALLED_APPS=['django.contrib.admin.apps.SimpleAdminConfig', 'django.contrib.auth',
        'django.contrib.contenttypes', 'django.contrib.sessions'] +
        [AppConfig(name, importlib.import_module(name)) for name in apps],
    DATABASES={name: {'ENGINE': 'django.db.backends.dummy'} for name in ('default', 'enrolment')},
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
    ROOT_URLCONF=__name__, ALLOWED_HOSTS=['localhost', '127.0.0.1'],
    MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware'],
    LOGGING_CONFIG=None)
db_guard = patch.object(BaseDatabaseWrapper, 'ensure_connection',
    side_effect=AssertionError('Database access forbidden in live verification'))
db_guard.start()
import django
django.setup()
from django.core.asgi import get_asgi_application
from django.urls import path
from learner_api.studio_ai import views, context, provider
from learner_api.studio_ai.tools import AuthorizedTools
from old_otjh.service import ServiceError
from aiohttp import web

EVIDENCE = ROOT / 'docs/frontend-features/studio-ai/live-evidence'
EVIDENCE.mkdir(parents=True, exist_ok=True)

def activity(id, title, type, **extra):
    return dict(id=id, title=title, type=type, isQuiz=False, status='not-started',
        expectedHours=.5, actualHours=0, durationMinutes=10, quizDuration=None,
        quizTimeUnit=None, ksbCodes=[], contentAvailable=True, **extra)

rows = [activity('reading-one', 'Understanding stakeholder needs', 'reading', pointNumber=1),
    activity('reading-two', 'KBC Book Reading: planning with purpose', 'reading', pointNumber=2,
        studio={'weeklyRole': 'chapter_reading'}),
    activity('podcast', 'Weekly podcast: making a plan that works', 'audio',
        sourceContentType='podcast', studio={'weeklyRole': 'podcast'}),
    activity('tutor', 'Discuss your planning approach', 'audio', pointNumber=2,
        sourceContentType='point_narrated', sourceReadingComponentIds=['reading-two'])]
rows[0]['status'] = 'completed'
week = dict(id='slot:M1:2', moduleId='M1', weekId='W2', slotNumber=2, weekNumber=2,
    kind='live-session', title='Week 02 — Planning with purpose', startDate='2026-11-02',
    endDate='2026-11-08', status='completed', progress=25, completedActivities=1,
    totalActivities=4, attendance='unmarked', sessionState='unmarked', holidayNote='', holidays=[])
current = dict(week, id='slot:M1:5', weekId='W5', slotNumber=5, weekNumber=5,
    title='Week 05 — Current scheduled week', status='current', startDate='2026-12-14', endDate='2026-12-20')
points = {'weeks': {'W2': {'moduleId': 'M1', 'points': [
    dict(id='P1', title='Understanding the goal', componentIds=['reading-one']),
    dict(id='P2', title='Planning with purpose', componentIds=['reading-two', 'tutor'])]}}}
plan = dict(modules=[dict(id='M1', title='Project foundations')], weeks=[week, current],
    selectedWeek=dict(weekId=week['id'], introduction='Synthetic planning practice.',
        learningOutcomes=['Explain how clear objectives support a useful plan.'], liveSession=None,
        summary=dict(ksbCount=0, achievedKsbCount=0, otjhHours=.5, plannedOtjhHours=2, untimedActivities=0), activities=rows))
fixture = dict(plan=plan, points=points)
(EVIDENCE / 'fixture.json').write_text(json.dumps(fixture), encoding='utf-8')
metrics = dict(configuredModel=os.environ['STUDIO_AI_MODEL'], database='dummy; connections blocked',
    maxProviderRequests=8, maxLiveTurns=2, requests=[], turns=[], tools=[], checks={})

def save():
    (EVIDENCE / 'provider-results.json').write_text(json.dumps(metrics, indent=2), encoding='utf-8')

def authenticate(request):
    mode = request.headers.get('X-Verification-Auth', 'learner')
    if mode == 'none':
        return None
    return SimpleNamespace(id=990071, subject_id=990072 if mode == 'other' else 990071,
        role='employer' if mode == 'employer' else 'learner')

def resolve(account, kind, pk, selection):
    context.authorize(account, kind, pk)
    if selection['moduleId'] != 'M1' or selection['weekId'] != week['id']:
        raise ServiceError('This assigned week is unavailable.', 'not_found', 404)
    return context.project(kind, plan, week, rows, points['weeks']['W2']['points'], selection.get('activityId'))

original_execute = AuthorizedTools.execute
def execute(self, name, args):
    result = original_execute(self, name, args)
    metrics['tools'].append(dict(name=name, arguments=args, result=result))
    return result

def record_usage(record, result):
    if result.usage:
        record['usage'] = result.usage.model_dump()
    if getattr(result, 'model', None):
        record['returnedModel'] = result.model

class MeasuredStream:
    def __init__(self, stream, record, started):
        self.stream, self.record, self.started = stream, record, started
    async def __aenter__(self):
        await self.stream.__aenter__()
        return self
    async def __aexit__(self, *args):
        self.record['totalSeconds'] = round(time.monotonic() - self.started, 3)
        save()
        return await self.stream.__aexit__(*args)
    async def __aiter__(self):
        async for chunk in self.stream:
            record_usage(self.record, chunk)
            if chunk.choices and chunk.choices[0].delta.content:
                self.record.setdefault('firstTextSeconds', round(time.monotonic() - self.started, 3))
                self.record['textChunks'] = self.record.get('textChunks', 0) + 1
            yield chunk

class MeasuredClient:
    def __init__(self, client):
        self.client = client
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
    async def create(self, **kwargs):
        if len(metrics['requests']) >= 8:
            raise provider.ProviderUnavailable('Live verification request budget reached.')
        record = dict(number=len(metrics['requests']) + 1, streaming=bool(kwargs.get('stream')))
        metrics['requests'].append(record)
        started = time.monotonic()
        if kwargs.get('stream'):
            # Instrumentation only: enable usage accounting without changing generation.
            kwargs['stream_options'] = {'include_usage': True}
        try:
            response = await self.client.chat.completions.create(**kwargs)
            if kwargs.get('stream'):
                return MeasuredStream(response, record, started)
            record_usage(record, response)
            record['finishReason'] = response.choices[0].finish_reason
            record['toolCalls'] = [c.function.name for c in response.choices[0].message.tool_calls or []]
            record['totalSeconds'] = round(time.monotonic() - started, 3)
            save()
            return response
        except Exception as error:
            # Never persist raw exception text/headers/request bodies.
            record['errorType'] = type(error).__name__
            record['httpStatus'] = getattr(error, 'status_code', None)
            save()
            raise
    async def close(self):
        await self.client.close()

def configured_client(*, async_mode=False):
    assert async_mode, 'Live verification requires native ASGI streaming'
    client, model = provider.configured_client(async_mode=True)
    assert str(client.base_url) == 'https://api.openai.com/v1/', 'Unexpected provider origin'
    return MeasuredClient(client), model

views.authenticate_request = authenticate
views.resolve = resolve
views.configured_client = configured_client
AuthorizedTools.execute = execute
urlpatterns = [path('learner_api/studio/<str:kind>/<int:pk>/ai/', views.chat)]
application = get_asgi_application()

# Run denied-destination checks without contacting the provider.
toolset = AuthorizedTools(authenticate(SimpleNamespace(headers={})), 'commercial', 990071,
    context.project('commercial', plan, week, rows, points['weeks']['W2']['points']))
for target in ('foreign-learner-activity', 'https://example.test/escape'):
    result = toolset.execute('get_navigation_destination', {'target_type': 'activity', 'target_id': target})
    assert 'error' in result and not toolset.actions
metrics['checks']['foreignAndUrlDestinationsRejected'] = True
metrics['tools'].clear()
if '--replay-only' in sys.argv:
    metrics = json.loads((EVIDENCE / 'provider-results.json').read_text(encoding='utf-8'))

async def bridge(request):
    if request.path == '/verification/metrics':
        return web.json_response(metrics)
    if request.path == '/verification/health':
        return web.json_response({'ready': True, 'model': metrics['configuredModel'], 'database': metrics['database']})
    mode = request.headers.get('X-Verification-Mode', 'live')
    if mode == 'replay' and request.method == 'POST':
        payload = await request.json()
        index = 0 if len(payload['messages']) == 1 else 1
        response = web.StreamResponse(headers={'Content-Type': 'application/x-ndjson', 'Cache-Control': 'no-store'})
        await response.prepare(request)
        for event in metrics['turns'][index]['events']:
            await response.write((json.dumps(event) + '\n').encode())
            await asyncio.sleep(.02)
        await response.write_eof()
        return response
    is_turn = request.method == 'POST' and mode == 'live' and not request.headers.get('X-Verification-Auth')
    if is_turn and len(metrics['turns']) >= 2:
        return web.json_response({'error': 'Two-turn live budget reached.'}, status=429)
    started = time.monotonic()
    turn = dict(number=len(metrics['turns']) + 1, events=[]) if is_turn else None
    if turn:
        metrics['turns'].append(turn)
    body = await request.read()
    incoming = asyncio.Queue()
    await incoming.put({'type': 'http.request', 'body': body, 'more_body': False})
    response = None
    async def send(message):
        nonlocal response
        if message['type'] == 'http.response.start':
            response = web.StreamResponse(status=message['status'])
            for k, v in message.get('headers', []):
                response.headers.add(k.decode('latin1'), v.decode('latin1'))
            await response.prepare(request)
        elif message['type'] == 'http.response.body':
            data = message.get('body', b'')
            if turn and data:
                for line in data.decode().splitlines():
                    event = json.loads(line)
                    turn['events'].append(event)
                    if event.get('type') == 'delta':
                        turn.setdefault('firstTextSeconds', round(time.monotonic() - started, 3))
            await response.write(data)
            if not message.get('more_body', False):
                await response.write_eof()
    scope = dict(type='http', asgi={'version': '3.0'}, http_version='1.1', method=request.method,
        scheme='http', path=request.path, raw_path=request.path.encode(), query_string=b'',
        root_path='', server=('localhost', 4179), client=('127.0.0.1', 0),
        headers=[(k.lower(), v) for k, v in request.raw_headers])
    # Failure injection tests the real endpoint's sanitization with no paid request.
    class FailedClient:
        def __init__(self):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
        async def create(self, **kwargs):
            import httpx
            import openai
            failure = request.headers.get('X-Verification-Failure', 'server')
            req = httpx.Request('POST', 'https://api.openai.com/v1/chat/completions')
            if failure == 'timeout':
                raise openai.APITimeoutError(request=req)
            status, error_type = {'auth': (401, openai.AuthenticationError),
                'rate': (429, openai.RateLimitError), 'server': (500, openai.InternalServerError)}[failure]
            raise error_type('SYNTHETIC_PRIVATE_PROVIDER_DETAIL',
                response=httpx.Response(status, request=req), body=None)
        async def close(self):
            pass
    try:
        if mode == 'provider-error':
            with patch.object(views, 'configured_client', return_value=(FailedClient(), metrics['configuredModel'])):
                await application(scope, incoming.get, send)
        elif mode == 'missing-config':
            with patch.object(views, 'configured_client', side_effect=provider.ProviderUnavailable('Studio AI is not configured yet. Please try again later.')):
                await application(scope, incoming.get, send)
        else:
            await application(scope, incoming.get, send)
    finally:
        if turn:
            turn['totalSeconds'] = round(time.monotonic() - started, 3)
            save()
    return response

app = web.Application()
app.router.add_route('*', '/{tail:.*}', bridge)
if __name__ == '__main__':
    print(json.dumps({'ready': True, 'model': metrics['configuredModel'], 'key': 'present (not displayed)',
        'database': metrics['database'], 'maxProviderRequests': 8, 'maxLiveTurns': 2}), flush=True)
    web.run_app(app, host='127.0.0.1', port=4179, access_log=None, print=None)
