"""Private CSRF-protected streaming endpoint; no persistence or write tools."""
import json
import logging
import threading
import time
from collections import OrderedDict
from contextlib import aclosing, closing

from django.db import DatabaseError
from django.core.handlers.asgi import ASGIRequest
from asgiref.sync import async_to_sync
from django.http import JsonResponse, StreamingHttpResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from login.sessions import authenticate_request
from old_otjh.service import ServiceError
from .context import authorize, resolve
from .tools import AuthorizedTools
from .provider import configured_client, ProviderUnavailable
from .agent import stream_answer, stream_answer_async
from . import intelligence
from learner_api.studio_read_context import studio_read_scope

logger = logging.getLogger(__name__)


def log_stream_failure(error):
    code = error.code if isinstance(error, ProviderUnavailable) else 'provider_or_transport'
    logger.warning('Studio AI stream failed: type=%s code=%s', type(error).__name__, code)


_lock = threading.Lock()
_rates = OrderedDict()


def allowed(account_id):
    # Bounded process-local limiter: no database cache writes. Deployment must
    # also apply an account-aware shared edge limit across multiple workers.
    now = time.monotonic()
    with _lock:
        while _rates and next(iter(_rates.values()))[-1] <= now - 60:
            _rates.popitem(last=False)
        attempts = [t for t in _rates.pop(account_id, []) if t > now - 60]
        if len(attempts) >= 8:
            _rates[account_id] = attempts
            return False
        attempts.append(now)
        _rates[account_id] = attempts
        while len(_rates) > 10000:
            _rates.popitem(last=False)
        return True


def parse(body):
    if len(body) > 24000:
        raise ValueError
    data = json.loads(body)
    if not isinstance(data, dict) or set(data) != {'selection', 'messages'}:
        raise ValueError
    selection, messages = data['selection'], data['messages']
    if selection is not None and (not isinstance(selection, dict) or not {'moduleId', 'weekId'} <= set(selection)
            or set(selection) - {'moduleId', 'weekId', 'activityId'}
            or any(not isinstance(v, str) or not 1 <= len(v) <= 180 for v in selection.values())):
        raise ValueError
    if not isinstance(messages, list) or not 1 <= len(messages) <= 12:
        raise ValueError
    for message in messages:
        if (not isinstance(message, dict) or set(message) != {'role', 'content'}
                or message['role'] not in ('user', 'assistant')
                or not isinstance(message['content'], str) or not message['content'].strip()
                or len(message['content']) > 3000):
            raise ValueError
    if messages[-1]['role'] != 'user' or sum(len(m['content']) for m in messages) > 12000:
        raise ValueError
    if selection is None and not intelligence.question(messages)[1]:
        raise ValueError
    return selection, messages


def private(response):
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_http_methods(['GET', 'POST'])
@csrf_protect
@studio_read_scope()
def chat(request, kind, pk):
    client = None
    async_mode = isinstance(request, ASGIRequest)
    try:
        account = authenticate_request(request)
        authorize(account, kind, pk)
        from learner_api.studio_eligibility import require_studio_module
        if request.method == 'GET':
            require_studio_module(kind, pk)
            return private(JsonResponse({'csrfToken': get_token(request)}))
        try:
            selection, messages = parse(request.body)
        except (ValueError, TypeError, UnicodeError):
            return private(JsonResponse({'error': 'Choose an assigned week and send a message of up to 3,000 characters.'}, status=400))
        require_studio_module(kind, pk, selection['moduleId'] if selection else None)
        if not allowed(account.id):
            response = private(JsonResponse({'error': 'Please wait a minute before asking another question.'}, status=429))
            response['Retry-After'] = '60'
            return response
        factual = intelligence.answer(request, account, kind, pk, selection, messages)
        if factual is not None:
            def factual_events():
                for event in factual:
                    yield json.dumps(event) + '\n'
            async def factual_async_events():
                for event in factual:
                    yield json.dumps(event) + '\n'
            response = private(StreamingHttpResponse(factual_async_events() if async_mode else factual_events(), content_type='application/x-ndjson'))
            response['X-Accel-Buffering'] = 'no'
            return response
        # Defence in depth: previous factual turns are never model context.
        safe_messages, private_turn = [], False
        for message in messages:
            if message['role'] == 'user':
                private_turn = bool(intelligence.intents(message['content']))
            if not private_turn:
                safe_messages.append(message)
        messages = safe_messages
        client, model = configured_client(async_mode=async_mode)
        from .knowledge.config import option
        from .routing import teaching_query
        from .week_reference import REFERENCE, READING
        question = messages[-1]['content']
        topic = teaching_query(messages)
        week_question = question if REFERENCE.search(question) or READING.search(question) else topic or question
        context = None
        if option('STUDIO_KNOWLEDGE_MODE', 'legacy') == 'hybrid' and topic:
            from .teaching_context import resolve_teaching
            context = resolve_teaching(account, kind, pk, selection, question=week_question)
        if context is None:
            context = resolve(account, kind, pk, selection, question=week_question)
        tools = AuthorizedTools(account, kind, pk, context)
        from .knowledge.config import enabled
        logger.info('Studio AI runtime mode=%s retriever=%s curriculum_enabled=%s query_embeddings_enabled=%s model=%s',
            option('STUDIO_KNOWLEDGE_MODE', 'legacy'), type(tools.retriever).__name__,
            enabled('STUDIO_AI_CONTENT_PROVIDER_ENABLED'), enabled('STUDIO_KNOWLEDGE_ALLOW_PAID'), model)
        if not async_mode:
            tools.query_client = client
    except ServiceError as error:
        if client: async_to_sync(client.close)() if async_mode else client.close()
        return private(JsonResponse({'error': str(error)}, status=error.status))
    except (DatabaseError, ProviderUnavailable) as error:
        if client: async_to_sync(client.close)() if async_mode else client.close()
        return private(JsonResponse({'error': str(error) if isinstance(error, ProviderUnavailable)
            else 'Your assigned week could not be verified. Please retry.'}, status=503))

    def events():
        try:
            yield json.dumps({'type': 'status', 'text': 'Checking your selected week…'}) + '\n'
            with closing(stream_answer(client, model, tools, messages)) as answers:
                for event in answers:
                    if event.get('type') == 'done':
                        logger.info('Studio AI stream completed retriever=%s sources=%s metrics=%s',
                            type(tools.retriever).__name__, len(event.get('sources', [])), event.get('metrics', {}))
                    yield json.dumps(event) + '\n'
        except GeneratorExit:
            raise
        except Exception as error:
            log_stream_failure(error)
            # Provider exceptions may include request data; never log or return them.
            yield json.dumps({'type': 'error', 'message': 'Studio AI could not finish this answer. Please retry.'}) + '\n'
        finally:
            client.close()
    async def async_events():
        try:
            yield json.dumps({'type': 'status', 'text': 'Checking your selected week…'}) + '\n'
            async with aclosing(stream_answer_async(client, model, tools, messages)) as answers:
                async for event in answers:
                    if event.get('type') == 'done':
                        logger.info('Studio AI stream completed retriever=%s sources=%s metrics=%s',
                            type(tools.retriever).__name__, len(event.get('sources', [])), event.get('metrics', {}))
                    yield json.dumps(event) + '\n'
        except Exception as error:
            log_stream_failure(error)
            yield json.dumps({'type': 'error', 'message': 'Studio AI could not finish this answer. Please retry.'}) + '\n'
        finally:
            await client.close()
    response = private(StreamingHttpResponse(async_events() if async_mode else events(), content_type='application/x-ndjson'))
    response['X-Accel-Buffering'] = 'no'
    return response
