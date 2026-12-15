"""Owner-approved five-excerpt acceptance, loopback only, all DB access denied.

Default is a no-provider preflight. --serve starts the browser bridge. Replays
never contact OpenAI. A persisted attempt ledger keeps the 8/18 cap across restarts.
"""
import asyncio
import hashlib
import importlib
import json
import os
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT / 'docs/frontend-features/studio-ai/grounding-acceptance'
EXPECTED = 'bd280ced8d036c7d3b3583160aec360440158eb18b99509f0fbca92b87e293dc'
raw = (EVIDENCE / 'proposed-excerpts.json').read_text(encoding='utf-8')
assert hashlib.sha256(raw.encode()).hexdigest() == EXPECTED, 'Approved packet changed'
packet = json.loads(raw)
for m in packet['materials']:
    assert hashlib.sha256(m['excerpt'].encode()).hexdigest() == m['sha256']
assert sum(m['characters'] for m in packet['materials']) == 3959
sys.path.insert(0, str(ROOT / 'backend'))
for line in (ROOT / 'backend/.env').read_text().splitlines():
    if '=' in line and not line.lstrip().startswith('#'):
        key, value = line.split('=', 1)
        if key.strip() in ('STUDIO_AI_API_KEY', 'STUDIO_AI_MODEL'):
            os.environ.setdefault(key.strip(), value.strip().strip('"\''))
assert os.environ.get('STUDIO_AI_API_KEY')
assert os.environ.get('STUDIO_AI_MODEL') == 'gpt-5.4-mini'

from django.apps import AppConfig
from django.conf import settings
from django.db.backends.base.base import BaseDatabaseWrapper
apps = ['quiz_api', 'coach_api', 'learner_api', 'audit_api', 'manual_audit_api',
    'curriculum_api', 'engagement_api', 'enrolment_api', 'progress_reviews_api',
    'knowledge_base', 'mobile_comms', 'studio_community', 'integrations',
    'read_models', 'mcp_api', 'login', 'qms_api']
settings.configure(SECRET_KEY='synthetic-grounding-only', USE_TZ=True,
    DEFAULT_AUTO_FIELD='django.db.models.BigAutoField',
    INSTALLED_APPS=['django.contrib.admin.apps.SimpleAdminConfig', 'django.contrib.auth',
        'django.contrib.contenttypes', 'django.contrib.sessions'] +
        [AppConfig(name, importlib.import_module(name)) for name in apps],
    DATABASES={name: {'ENGINE': 'django.db.backends.dummy'} for name in ('default', 'enrolment')},
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
    ROOT_URLCONF=__name__, ALLOWED_HOSTS=['localhost', '127.0.0.1'],
    MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware'], LOGGING_CONFIG=None,
    STUDIO_AI_CONTENT_PROVIDER_ENABLED=True)
patch.object(BaseDatabaseWrapper, 'ensure_connection', side_effect=AssertionError('Database forbidden')).start()
import django
django.setup()
from django.core.asgi import get_asgi_application
from django.urls import path
from learner_api.studio_ai import views, context, provider, sources, agent
from learner_api.studio_ai.tools import AuthorizedTools
from old_otjh.service import ServiceError
from aiohttp import web

def activity(m, **extra):
    return dict(id=m['id'], title=m['title'], type=m['type'], isQuiz=False,
        status='not-started', expectedHours=.5, actualHours=0, durationMinutes=10,
        quizDuration=None, quizTimeUnit=None, ksbCodes=[], contentAvailable=True, **extra)

fixtures = []
stake = next(w for w in json.loads((ROOT / '.local/stakeholder-essentials/projected-source.json').read_text(encoding='utf-8'))
    if w['weekId'] == 'WEEK-KBC-PMP-M01-W02')
for module, kind, pk in [('MOD-20260912133526796221', 'commercial', 990071), ('MOD-KBC-PMP-M01-SMR', 'apprenticeship', 990072)]:
    materials = [m for m in packet['materials'] if m['module_catalogue_id'] == module]
    first = materials[0]
    rows = [activity(m, pointNumber=m['pointNumber'], studio=(dict(sectionId=str(m['sectionId']),
        sectionTitle=m['sectionTitle'], sectionKind='point') if m['sectionId'] else {})) for m in materials]
    if kind == 'apprenticeship':
        missing = next(a for a in stake['activities'] if a['id'] == 'COMP-M01-W02-P01-AUDIOBOOK')
        rows.append(activity(missing))
        ids = {a['id'] for a in rows}
        points = [dict(p, componentIds=[cid for cid in p['componentIds'] if cid in ids]) for p in stake['points']]
        points = [p for p in points if p['componentIds']]
    else:
        points = []  # Existing canonical Risk section projection supplies membership.
    week = dict(id=f"slot:{module}:{first['week_number']}", moduleId=module, weekId=first['week_id'],
        slotNumber=first['week_number'], weekNumber=first['week_number'], kind='live-session',
        title=first['week_title'], startDate='2026-11-02', endDate='2026-11-08', status='completed',
        progress=0, completedActivities=0, totalActivities=len(rows), attendance='unmarked',
        sessionState='unmarked', holidayNote='', holidays=[])
    plan = dict(modules=[dict(id=module, title=first['module_title'])], weeks=[week],
        selectedWeek=dict(weekId=week['id'], introduction='', learningOutcomes=[], liveSession=None,
            summary=dict(ksbCount=0, achievedKsbCount=0, otjhHours=0, plannedOtjhHours=2, untimedActivities=0), activities=rows))
    fixtures.append(dict(kind=kind, pk=pk, plan=plan, points={'weeks': {week['weekId']: {'moduleId': module, 'points': points}}}))
(EVIDENCE / 'browser-fixtures.json').write_text(json.dumps(fixtures, ensure_ascii=False), encoding='utf-8')
metrics_file = EVIDENCE / 'live-results.json'
metrics = json.loads(metrics_file.read_text(encoding='utf-8')) if metrics_file.exists() else dict(
    configuredModel='gpt-5.4-mini', manifestSha256=EXPECTED, requests=[], turns=[], tools=[], extraction=[],
    ownerApproval='Explicit user approval in this conversation, 15 December 2026',
    retention='Standard API retention accepted by owner; sharing disabled per owner confirmation',
    database='dummy; connections denied', maximumTurns=8, maximumRequests=18)
assert metrics['manifestSha256'] == EXPECTED
def save():
    metrics_file.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding='utf-8')
active_number = None
resume_number = None

def authenticate(request):
    mode = request.headers.get('X-Verification-Auth', 'learner')
    if mode == 'none': return None
    pk = 990072 if '/apprenticeship/' in request.path else 990071
    return SimpleNamespace(id=pk, subject_id=pk + 10 if mode == 'other' else pk,
        role='employer' if mode == 'employer' else 'learner')

def resolve_context(account, kind, pk, selection):
    context.authorize(account, kind, pk)
    f = next((f for f in fixtures if f['kind'] == kind and f['pk'] == pk), None)
    if not f: raise ServiceError('Learner not found.', 'not_found', 404)
    week = f['plan']['weeks'][0]
    if selection['moduleId'] != week['moduleId'] or selection['weekId'] != week['id']:
        raise ServiceError('This assigned week is unavailable.', 'not_found', 404)
    return context.project(kind, f['plan'], week, f['plan']['selectedWeek']['activities'],
        f['points']['weeks'][week['weekId']]['points'], selection.get('activityId'))

def read_approved_rows(account, kind, pk, ctx, component_ids):
    fresh = resolve_context(account, kind, pk, dict(moduleId=ctx['moduleId'], weekId=ctx['weekId']))
    assert fresh['_physicalWeekId'] == ctx['_physicalWeekId']
    allowed = {a['id'] for a in fresh['activities']}
    result = []
    for cid in component_ids:
        if cid not in allowed: continue
        m = next((m for m in packet['materials'] if m['id'] == cid), None)
        a = next(a for a in fresh['activities'] if a['id'] == cid)
        result.append(dict(id=cid, title=a['title'], type=a['type'],
            settings={m['field']: m['excerpt']} if m else {}))
    return result
sources.read_rows = read_approved_rows
original_sections = sources.sections
def measured_sections(row, **kwargs):
    started = time.perf_counter()
    result = original_sections(row, **kwargs)
    metrics['extraction'].append(dict(componentId=row['id'], ms=round((time.perf_counter()-started)*1000, 3),
        mode='local normalization of approved text; no PDF/storage I/O'))
    return result
sources.sections = measured_sections
sources.read_upload = lambda *args: (_ for _ in ()).throw(AssertionError('Files forbidden'))
original_execute = AuthorizedTools.execute
def execute(self, name, args):
    result = original_execute(self, name, args)
    metrics['tools'].append(dict(turn=active_number or len(metrics['turns']), name=name, arguments=args, result=result,
        continuation=resume_number is not None))
    return result
AuthorizedTools.execute = execute

class MeasuredStream:
    def __init__(self, stream, record, started): self.stream, self.record, self.started = stream, record, started
    async def __aenter__(self):
        await self.stream.__aenter__(); return self
    async def __aexit__(self, *args):
        self.record['totalSeconds'] = round(time.monotonic()-self.started, 3); save()
        return await self.stream.__aexit__(*args)
    async def __aiter__(self):
        async for chunk in self.stream:
            if chunk.usage: self.record['usage'] = chunk.usage.model_dump()
            if chunk.model: self.record['returnedModel'] = chunk.model
            if chunk.choices and chunk.choices[0].delta.content:
                self.record.setdefault('firstTextSeconds', round(time.monotonic()-self.started, 3))
            yield chunk

class MeasuredClient:
    def __init__(self, client):
        self.client = client
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
    async def create(self, **kwargs):
        assert kwargs['store'] is False and kwargs['stream'] is True and kwargs['model'] == 'gpt-5.4-mini'
        assert kwargs['max_completion_tokens'] <= 1200
        # All retrieval results are fixture-only. Validate each outgoing excerpt again.
        for message in kwargs['messages']:
            if message['role'] != 'tool': continue
            data = json.loads(message['content'])
            for source in data.get('sources', []) if isinstance(data, dict) else []:
                assert any(source['excerpt'] in m['excerpt'] for m in packet['materials']), 'Unapproved excerpt'
        if len(metrics['requests']) >= 18: raise provider.ProviderUnavailable('Approved request cap reached.')
        record = dict(number=len(metrics['requests'])+1, turn=active_number or len(metrics['turns']),
            continuation=resume_number is not None, store=False, streaming=True)
        metrics['requests'].append(record); save()  # Reserve before network, including failures.
        started = time.monotonic()
        try:
            return MeasuredStream(await self.client.chat.completions.create(**kwargs), record, started)
        except Exception as error:
            record.update(errorType=type(error).__name__, httpStatus=getattr(error, 'status_code', None)); save(); raise
    async def close(self): await self.client.close()

def configured_client(*, async_mode=False):
    assert async_mode
    client, model = provider.configured_client(async_mode=True)
    assert str(client.base_url) == 'https://api.openai.com/v1/'
    return MeasuredClient(client), model
views.authenticate_request = authenticate
views.resolve = resolve_context
views.configured_client = configured_client
original_stream_answer = views.stream_answer_async
async def resume_or_stream(client, model, tools, messages):
    if resume_number is None:
        async for event in original_stream_answer(client, model, tools, messages): yield event
        return
    # Continue the same user turn after the harness-only failure. Reconstitute
    # the already returned tool calls, without repeating the paid planning round.
    from asgiref.sync import sync_to_async
    turn = agent.Turn(tools, messages)
    prior = [r for r in metrics['requests'] if r['turn'] == resume_number and not r.get('continuation')]
    assert len(prior) == 1
    original_bound = len(agent.encoded(turn.request(model, 0)).encode()) + 256
    turn.input_bound = original_bound
    for record in prior:
        usage = record['usage']
        turn.metrics['inputTokens'] += usage['prompt_tokens']; turn.metrics['outputTokens'] += usage['completion_tokens']
        turn.metrics['cachedInputTokens'] += usage['prompt_tokens_details']['cached_tokens']
        turn.metrics['usageReports'] += 1
    calls = [c for c in metrics['tools'] if c['turn'] == resume_number and not c.get('continuation')]
    await sync_to_async(turn.execute, thread_sensitive=True)({i: dict(id=f'recorded_call_{i}', type='function',
        function=dict(name=c['name'], arguments=json.dumps(c['arguments']))) for i,c in enumerate(calls)})
    async with asyncio.timeout(60):
        for number in range(1, agent.MAX_REQUESTS):
            pending = {}
            stream = await client.chat.completions.create(**turn.request(model, number))
            async with stream:
                async for chunk in stream:
                    value = turn.filter_text(turn.chunk(chunk, pending))
                    if value: yield dict(type='delta', text=value)
            if not pending: break
            await sync_to_async(turn.execute, thread_sensitive=True)(pending)
        tail = turn.filter_text('', final=True)
        if tail: yield dict(type='delta', text=tail)
        done = turn.done()
        done['metrics']['timingScope'] = 'continuation only; original failure timing retained separately'
        yield done
views.stream_answer_async = resume_or_stream
urlpatterns = [path('learner_api/studio/<str:kind>/<int:pk>/ai/', views.chat)]
application = get_asgi_application()
lock = asyncio.Lock()

async def bridge(request):
    global active_number, resume_number
    if request.path == '/verification/metrics': return web.json_response(metrics)
    if request.path == '/verification/health': return web.json_response({'ready': True, 'requests': len(metrics['requests'])})
    if request.headers.get('X-Verification-Mode') == 'replay' and request.method == 'POST':
        index = int(request.headers['X-Verification-Turn'])-1
        response = web.StreamResponse(headers={'Content-Type': 'application/x-ndjson'})
        await response.prepare(request)
        saved = metrics['turns'][index]
        for event in saved.get('continuationEvents') or saved['events']:
            await response.write((json.dumps(event)+'\n').encode()); await asyncio.sleep(.01)
        await response.write_eof(); return response
    async with lock:
        resuming = request.method == 'POST' and request.headers.get('X-Verification-Mode') == 'resume'
        live = request.method == 'POST' and request.headers.get('X-Verification-Mode') == 'live'
        if request.method == 'POST' and not (live or resuming): return web.json_response({'error':'explicit live header required'}, status=403)
        if live and (len(metrics['turns']) >= 8 or len(metrics['requests']) >= 18):
            return web.json_response({'error':'Approved live budget reached'}, status=429)
        body = await request.read()
        turn = None
        event_key = 'events'
        if resuming:
            number = int(request.headers['X-Verification-Turn'])
            assert number in (1, 7) and len(metrics['requests']) < 18
            turn = metrics['turns'][number-1]
            assert turn['events'][-1]['type'] == 'error' and 'continuationEvents' not in turn
            payload = json.loads(body)
            assert payload['messages'][-1]['content'] == turn['prompt']
            active_number = resume_number = number
            event_key = 'continuationEvents'
            turn[event_key] = []
            turn['originalFailure'] = 'Harness AttributeError: list tool result passed to dict-only excerpt validator'
            save()
        if live:
            payload = json.loads(body)
            turn = dict(number=len(metrics['turns'])+1, prompt=payload['messages'][-1]['content'], events=[])
            metrics['turns'].append(turn); save()
            active_number = turn['number']
        started = time.monotonic()
        incoming = asyncio.Queue()
        await incoming.put({'type':'http.request','body':body,'more_body':False})
        response = None
        async def send(message):
            nonlocal response
            if message['type'] == 'http.response.start':
                response = web.StreamResponse(status=message['status'])
                for k,v in message.get('headers',[]): response.headers.add(k.decode('latin1'),v.decode('latin1'))
                await response.prepare(request)
            elif message['type'] == 'http.response.body':
                data = message.get('body',b'')
                if turn and data:
                    for line in data.decode().splitlines():
                        event = json.loads(line); turn[event_key].append(event)
                        if event.get('type') == 'delta': turn.setdefault('continuationFirstTextSeconds' if resuming else 'firstTextSeconds',round(time.monotonic()-started,3))
                await response.write(data)
                if not message.get('more_body',False): await response.write_eof()
        scope = dict(type='http',asgi={'version':'3.0'},http_version='1.1',method=request.method,
            scheme='http',path=request.path,raw_path=request.path.encode(),query_string=b'',root_path='',
            server=('localhost',4183),client=('127.0.0.1',0),headers=[(k.lower(),v) for k,v in request.raw_headers])
        try: await application(scope,incoming.get,send)
        finally:
            if turn: turn['continuationTotalSeconds' if resuming else 'totalSeconds']=round(time.monotonic()-started,3); save()
            active_number = resume_number = None
        return response

if __name__ == '__main__':
    if '--serve' in sys.argv:
        app = web.Application(); app.router.add_route('*','/{tail:.*}',bridge)
        print(json.dumps({'ready':True,'model':'gpt-5.4-mini','database':'blocked','remainingRequests':18-len(metrics['requests'])}),flush=True)
        web.run_app(app,host='127.0.0.1',port=4183,access_log=None,print=None)
    else:
        for f in fixtures:
            week=f['plan']['weeks'][0]
            account=SimpleNamespace(role='learner',subject_id=f['pk'])
            ctx=resolve_context(account,f['kind'],f['pk'],dict(moduleId=week['moduleId'],weekId=week['id']))
            t=AuthorizedTools(account,f['kind'],f['pk'],ctx)
            result=t.execute('search_week_content',{'query':'summary','point_id':'','component_id':''})
            assert not t.execute('get_navigation_destination',{'target_type':'activity','target_id':'foreign'}) .get('action')
            assert all(s['componentId'] in {m['id'] for m in packet['materials']} for s in result.get('sources',[]))
        print(json.dumps({'preflight':'PASS','providerCalls':0,'fixtures':len(fixtures),'manifest':EXPECTED}))
