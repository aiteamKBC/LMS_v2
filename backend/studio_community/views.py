"""Studio group messaging. GETs never create membership or communication rows."""
import functools
import json
import logging
import uuid
from datetime import timedelta
from django.db import DatabaseError, transaction, connection
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect
from . import identity
from .models import Community, Profile, Membership, Conversation, Message, ReadCursor, Report

log = logging.getLogger(__name__)


def endpoint(methods):
    def decorate(fn):
        @csrf_protect
        @functools.wraps(fn)
        def wrapped(request, *args, **kwargs):
            try:
                if request.method not in methods:
                    return JsonResponse({'error': 'Method not allowed.'}, status=405)
                if connection.vendor != 'postgresql':
                    return JsonResponse({'error': 'Community requires its PostgreSQL storage to be configured.'}, status=503)
                request.community_user = identity.authenticate(request)
                response = fn(request, *args, **kwargs)
            except identity.AccessError as exc:
                response = JsonResponse({'error': exc.message}, status=exc.status)
            except (ValueError, TypeError, KeyError):
                response = JsonResponse({'error': 'Check the supplied fields and try again.'}, status=400)
            except DatabaseError:
                log.warning('Community database unavailable', exc_info=False)
                response = JsonResponse({'error': 'Community is temporarily unavailable. Please try again.'}, status=503)
            response['Cache-Control'] = 'private, no-store'
            response['X-Content-Type-Options'] = 'nosniff'
            return response
        return wrapped
    return decorate


def payload(request, allowed):
    if len(request.body) > 20000:
        raise ValueError()
    value = json.loads(request.body)
    if not isinstance(value, dict) or set(value) - set(allowed):
        raise ValueError()
    return value


def text(value, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or '\x00' in value:
        raise ValueError()
    return value.strip()


def profile_data(profile):
    return {'id': str(profile.pk), 'displayName': profile.display_name,
            'photoUrl': f'/learner_api/community/photos/{profile.pk}/' if profile.has_photo else None}


def current(request):
    person = request.community_user
    community = identity.community_for(person)
    return person, community, identity.member(person, community)


def conversation_for(request, conversation_id, lock=False):
    person, community, profile = current(request)
    query = Conversation.objects.select_for_update() if lock else Conversation.objects
    conversation = query.filter(pk=conversation_id, community=community).first()
    if not conversation:
        raise identity.AccessError()
    if conversation.kind == 'private':
        if person.learner_id not in (conversation.learner_a, conversation.learner_b):
            raise identity.AccessError()
        other_id = conversation.learner_b if person.learner_id == conversation.learner_a else conversation.learner_a
        identity.member(identity.learner(other_id), community)
    return conversation, profile


def conversation_data(conversation, profile):
    cursor = ReadCursor.objects.filter(conversation=conversation, profile=profile).first()
    unread = conversation.messages.filter(id__gt=cursor.message_id if cursor else 0, hidden=False).exclude(sender=profile).count()
    peer = None
    if conversation.kind == 'private':
        other = conversation.learner_b if profile.pk == conversation.learner_a else conversation.learner_a
        peer = profile_data(Profile.objects.get(pk=other))
    return {'id': str(conversation.pk), 'kind': conversation.kind, 'peer': peer, 'unread': unread}


@endpoint({'GET'})
def bootstrap(request):
    person = request.community_user
    community = identity.community_for(person)
    profile = Profile.objects.filter(pk=person.learner_id).first()
    if profile and profile.suspended:
        raise identity.AccessError('Your Community access has been suspended. Please contact your college team.')
    membership = Membership.objects.filter(community=community, profile=profile).first() if community and profile else None
    if membership and membership.revoked:
        raise identity.AccessError('Your Community membership has been revoked. Please contact your college team.')
    return JsonResponse({'csrfToken': get_token(request), 'joined': bool(membership),
        'profile': profile_data(profile) if profile else {'id': str(person.learner_id), 'displayName': person.name[:80], 'photoUrl': None},
        'community': {'id': str(community.pk) if community else None, 'programmeId': person.programme_id,
            'cohortId': person.cohort_id, 'groupId': person.group_id, 'programme': person.programme,
            'cohort': person.cohort, 'group': person.group}})


@endpoint({'POST'})
def join(request):
    name = text(payload(request, {'displayName'})['displayName'], 80)
    with transaction.atomic():
        person = identity.authenticate(request)
        community, _ = Community.objects.get_or_create(**person.placement)
        profile, _ = Profile.objects.get_or_create(pk=person.learner_id, defaults={'display_name': name})
        profile = Profile.objects.select_for_update().get(pk=profile.pk)
        if profile.suspended:
            raise identity.AccessError()
        membership, _ = Membership.objects.get_or_create(community=community, profile=profile)
        if membership.revoked:
            raise identity.AccessError()
        profile.display_name = name
        profile.save(update_fields=['display_name'])
        Conversation.objects.get_or_create(community=community, kind='group', learner_a=0, learner_b=0)
    return JsonResponse({'joined': True})


@endpoint({'POST'})
def profile(request):
    name = text(payload(request, {'displayName'})['displayName'], 80)
    _, _, row = current(request)
    row.display_name = name
    row.save(update_fields=['display_name'])
    return JsonResponse(profile_data(row))


@endpoint({'GET'})
def members(request):
    _, community, _ = current(request)
    people = sorted(identity.roster(community), key=lambda p: (p.display_name.casefold(), p.pk))
    return JsonResponse({'members': [profile_data(p) for p in people], 'count': len(people)})


@endpoint({'GET', 'POST'})
def conversations(request):
    person, community, profile = current(request)
    if request.method == 'POST':
        other_id = int(payload(request, {'memberId'})['memberId'])
        if other_id == person.learner_id:
            raise ValueError()
        identity.member(identity.learner(other_id), community)
        a, b = sorted([person.learner_id, other_id])
        row, _ = Conversation.objects.get_or_create(community=community, kind='private', learner_a=a, learner_b=b)
        return JsonResponse(conversation_data(row, profile))
    rows = Conversation.objects.filter(community=community).filter(Q(kind='group') | Q(learner_a=profile.pk) | Q(learner_b=profile.pk)).order_by('kind', 'id')
    result = []
    eligible = {p.pk for p in identity.roster(community)}
    for row in rows:
        if row.kind == 'private' and not {row.learner_a, row.learner_b}.issubset(eligible):
            continue
        result.append(conversation_data(row, profile))
    return JsonResponse({'conversations': result})


def message_data(row):
    return {'id': str(row.pk), 'senderId': str(row.sender_id), 'senderName': row.sender_name,
            'body': '' if row.hidden else row.body, 'hidden': row.hidden,
            'createdAt': row.created_at.isoformat(), 'clientId': str(row.client_id)}


@endpoint({'GET', 'POST'})
def messages(request, conversation_id):
    conversation, profile = conversation_for(request, conversation_id)
    if request.method == 'GET':
        before = int(request.GET.get('before', '0'))
        after = int(request.GET.get('after', '0'))
        if before < 0 or after < 0 or (before and after):
            raise ValueError()
        query = conversation.messages.all()
        if before:
            query = query.filter(id__lt=before)
        if 'after' in request.GET:
            rows = list(query.filter(id__gt=after).order_by('id')[:101])
            return JsonResponse({'messages': [message_data(r) for r in rows[:100]], 'nextBefore': None,
                                 'nextAfter': str(rows[99].pk) if len(rows) > 100 else None})
        rows = list(query.order_by('-id')[:41])
        older = len(rows) > 40
        rows = rows[:40]
        return JsonResponse({'messages': [message_data(r) for r in reversed(rows)], 'nextBefore': str(rows[-1].pk) if older else None})
    data = payload(request, {'body', 'clientId'})
    content, nonce = text(data['body'], 4000), uuid.UUID(text(data['clientId'], 36))
    with transaction.atomic():
        # Sender lock makes rate checks and retry handling safe across threads.
        profile = Profile.objects.select_for_update().get(pk=profile.pk)
        request.community_user = identity.authenticate(request)
        conversation, _ = conversation_for(request, conversation_id, lock=True)
        prior = Message.objects.filter(sender=profile, client_id=nonce).first()
        if prior:
            if prior.body != content or prior.conversation_id != conversation.pk:
                raise identity.AccessError('This message retry does not match the original.', 409)
            return JsonResponse(message_data(prior))
        if Message.objects.filter(sender=profile, created_at__gte=timezone.now()-timedelta(minutes=1)).count() >= 30:
            raise identity.AccessError('Please wait a minute before sending more messages.', 429)
        row = Message.objects.create(conversation=conversation, sender=profile, sender_name=profile.display_name, body=content, client_id=nonce)
    return JsonResponse(message_data(row), status=201)


@endpoint({'POST'})
def read(request, conversation_id):
    message_id = int(payload(request, {'messageId'})['messageId'])
    with transaction.atomic():
        conversation, profile = conversation_for(request, conversation_id, lock=True)
        if not conversation.messages.filter(pk=message_id).exists():
            raise ValueError()
        cursor, _ = ReadCursor.objects.get_or_create(conversation=conversation, profile=profile)
        cursor.message_id = max(cursor.message_id, message_id)
        cursor.save(update_fields=['message_id'])
    return JsonResponse({'readThrough': str(cursor.message_id)})


@endpoint({'POST'})
def report(request, conversation_id, message_id):
    reason = text(payload(request, {'reason'})['reason'], 500)
    conversation, profile = conversation_for(request, conversation_id)
    message = conversation.messages.filter(pk=message_id).first()
    if not message:
        raise identity.AccessError()
    with transaction.atomic():
        Profile.objects.select_for_update().get(pk=profile.pk)
        if Report.objects.filter(reporter=profile, created_at__gte=timezone.now()-timedelta(hours=1)).count() >= 10:
            raise identity.AccessError('Please wait before reporting more messages.', 429)
        Report.objects.get_or_create(message=message, reporter=profile, defaults={'reason': reason})
    return JsonResponse({'reported': True})


@endpoint({'GET', 'POST'})
def photo(request, learner_id):
    from azure.core.exceptions import AzureError
    from learner_api.profile_photo import normalize_photo, photo_bytes
    person = request.community_user
    if learner_id != person.learner_id:
        if request.method != 'GET':
            raise identity.AccessError()
        _, community, _ = current(request)
        identity.member(identity.learner(learner_id), community)
    row = Profile.objects.filter(pk=learner_id).first()
    if row and row.suspended:
        raise identity.AccessError()
    if request.method == 'POST':
        upload = request.FILES.get('photo')
        if upload is None:
            raise ValueError()
        content = normalize_photo(upload)
    elif not row or not row.has_photo:
        return HttpResponse(status=204)
    try:
        content = photo_bytes(learner_id, content) if request.method == 'POST' else photo_bytes(learner_id)
        if request.method == 'POST':
            row, _ = Profile.objects.get_or_create(pk=learner_id, defaults={'display_name': person.name[:80]})
            row.has_photo = True
            row.save(update_fields=['has_photo'])
    except (AzureError, RuntimeError):
        return JsonResponse({'error': 'Your photo could not be saved or loaded. Please try again.'}, status=503)
    return HttpResponse(content, content_type='image/jpeg') if content else HttpResponse(status=204)
