"""Chat API shared by the learner app and the coach page."""
import functools
import json
import logging
import re
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.db import DatabaseError, connection, transaction
from django.db.models import Q
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt

from . import files, images, photos, realtime, voices
from .members import COACH, LEARNER, AccessError, Directory, authenticate, is_reviewer, open_to, signed_in
from .models import Attachment, Block, Message, Reaction, ReadCursor, Thread

logger = logging.getLogger(__name__)

MAX_BODY = 4000
MAX_REQUEST_BYTES = 64_000  # 4000 characters, even when every one is JSON-escaped
MAX_UPLOAD_BYTES = images.MAX_IMAGES * images.MAX_BYTES + MAX_REQUEST_BYTES
PAGE_SIZE = 50
LONG_PAGE, ABOVE = 500, 10  # for going straight to an old message, with a few before it
QUOTE_LENGTH = 200
DELETE_WITHIN = timedelta(hours=1)
SENDS_PER_MINUTE = 30
REACTIONS = ('👍', '❤️', '😂', '😮', '😢', '🙏')
REACTIONS_PER_MINUTE = 60
SEND_LOCK = 0x4D534753  # advisory-lock namespace for one account's sends


def error(message, status):
    return JsonResponse({'error': message}, status=status)


def endpoint(*methods, who=authenticate, when_off=None):
    def decorate(view):
        @csrf_exempt  # replaced by the X-Requested-With and Origin checks below
        @functools.wraps(view)
        def wrapped(request, *args, **kwargs):
            try:
                response = handle(request, *args, **kwargs)
            except AccessError as exc:
                response = error(exc.message, exc.status)
            except (ValueError, TypeError, KeyError, RecursionError):
                response = error('The request is invalid.', 400)
            except DatabaseError:
                logger.exception('Messaging database request failed.')
                response = error('Messaging is temporarily unavailable.', 503)
            response.setdefault('Cache-Control', 'private, no-store')
            return response

        def handle(request, *args, **kwargs):
            if not settings.MESSAGING_ENABLED:
                if when_off is not None:
                    return JsonResponse(when_off)
                return error('Messaging is not enabled yet.', 503)
            if request.method not in methods:
                return error('Method not allowed.', 405)
            if request.method != 'GET':
                if request.headers.get('X-Requested-With') != 'XMLHttpRequest':
                    return error('Missing request security header.', 403)
                origin = request.headers.get('Origin')
                # The site itself, or an address the server is configured to trust when a proxy changes the host.
                if origin and origin not in {request.build_absolute_uri('/').rstrip('/'), *settings.CSRF_TRUSTED_ORIGINS}:
                    return error('Origin not permitted.', 403)
            directory = Directory()
            return view(request, who(request, directory), directory, *args, **kwargs)
        return wrapped
    return decorate


def read_json(request):
    if len(request.body) > MAX_REQUEST_BYTES:
        raise ValueError
    value = json.loads(request.body)
    if not isinstance(value, dict):
        raise ValueError
    return value


def only(data, *allowed):
    """Refuse unknown fields, so a client can never believe it chose the sender."""
    if set(data) - set(allowed):
        raise ValueError


def number(value):
    if isinstance(value, bool) or not re.fullmatch(r'[0-9]{1,18}', str(value)):
        raise ValueError
    return int(value)


@endpoint('GET', who=lambda request, directory: signed_in(request), when_off={'open': False, 'reviewer': False, 'files': False})
def access(request, account, directory):
    """Whether to show this person the chat at all. An answer, not an error, for those it is not open to."""
    return JsonResponse({'open': open_to(account), 'reviewer': is_reviewer(account),
                         'files': open_to(account) and settings.MESSAGING_FILES_ENABLED})


@endpoint('GET')
def session(request, person, directory):
    return JsonResponse({
        'accountId': str(person.account_id), 'role': person.kind, 'name': person.name,
        'cohortId': person.cohort_id, 'groupId': person.group_id,
        'groupName': directory.group_names([person.group_id]).get(person.group_id, ''),
    })


@endpoint('GET')
def connect(request, person, directory):
    """Where to listen for new messages, with a short-lived token for this sign-in."""
    return JsonResponse(realtime.connection_details(request.login_session))


@endpoint('GET')
def people(request, person, directory):
    coach = directory.coaches([person.coach_email]).get(person.coach_email) if person.kind == LEARNER else None
    ids = directory.group_ids(person)
    members, names = directory.groups(ids), directory.group_names(ids)
    peers = directory.peers(person)
    pictures = photos.ids([*map(photos.person_key, [person, *peers, *([coach] if coach else [])]), *map(photos.group_key, ids)])

    def shown(member):
        return {'name': member.name, 'photo': pictures.get(photos.person_key(member))}
    return JsonResponse({
        'me': shown(person),
        'people': [{'id': str(peer.subject_id), **shown(peer)} for peer in peers],
        'coach': {'id': str(coach.subject_id), **shown(coach)} if coach else None,
        'groups': [{'id': value, 'name': names[value], 'memberCount': len(members[value]), 'photo': pictures.get(photos.group_key(value))}
                   for value in sorted(ids, key=lambda value: (names[value].casefold(), value))],
    })


def own_group(person, directory, data):
    """The group asked for, or a learner's own, when this person is in it."""
    group = data.get('groupId', person.group_id if person.kind == LEARNER else None)
    if not isinstance(group, str) or len(group) > 64 or group != group.strip():
        raise ValueError
    if group not in directory.group_ids(person):
        raise AccessError()
    return group


@endpoint('GET')
def group_members(request, person, directory):
    group = own_group(person, directory, request.GET)
    people = sorted(directory.groups([group])[group],
                    key=lambda member: (member.kind != COACH, member.name.casefold(), member.subject_id))
    pictures = photos.ids(map(photos.person_key, people))
    # Nothing more about them: everyone here already sees this beside the messages.
    return JsonResponse({'members': [{'id': str(member.subject_id), 'name': member.name, 'role': member.kind,
                                      'isMe': member.account_id == person.account_id,
                                      'photo': pictures.get(photos.person_key(member))} for member in people]})


def change_photo(request, person, key):
    if request.method == 'DELETE':
        photos.remove(key)
        return JsonResponse({'photo': None})
    if number(request.META.get('CONTENT_LENGTH') or 0) > images.MAX_BYTES:
        raise AccessError('Choose a photo no larger than 5 MB.', 400)
    only(request.POST)
    only(request.FILES, 'photo')
    return JsonResponse({'photo': photos.change(person, key, request.FILES['photo'])})


@endpoint('POST', 'DELETE')
def own_photo(request, person, directory):
    return change_photo(request, person, photos.person_key(person))


@endpoint('POST', 'DELETE')
def group_photo(request, person, directory):
    group = own_group(person, directory, request.GET)
    if person.kind != COACH:
        raise AccessError("Only the group's coach can change its photo.")
    return change_photo(request, person, photos.group_key(group))


@endpoint('GET')
def photo(request, person, directory, photo_id):
    return photos.respond(person, directory, photo_id)


def blocks_for(person):
    return set(Block.objects.filter(Q(blocker_id=person.subject_id) | Q(blocked_id=person.subject_id))
               .values_list('blocker_id', 'blocked_id'))


def unread_counts(ids, person):
    """Messages from other people after the last one read, by conversation.

    Written as a join: the query API can only look up the last one read again for
    every message, which is slow for somebody with a lot unread.
    """
    with connection.cursor() as cursor:
        cursor.execute('''
            SELECT t.id, count(*) FROM messaging.threads t
            LEFT JOIN messaging.read_cursors r ON r.thread_id = t.id AND r.account_id = %s
            JOIN messaging.messages m ON m.thread_id = t.id AND m.id > coalesce(r.message_id, 0) AND m.account_id <> %s
            WHERE t.id = ANY(%s) GROUP BY t.id''', [person.account_id, person.account_id, ids])
        return dict(cursor.fetchall())


def read_marks(ids):
    """How far each person has read, by conversation and account."""
    return {(thread, account): message for thread, account, message in
            ReadCursor.objects.filter(thread_id__in=ids).values_list('thread_id', 'account_id', 'message_id')}


def seen_through(thread, members, marks, account_id):
    """The last message that everyone else now in the conversation has read, or 0."""
    return min((marks.get((thread.pk, member.account_id), 0) for member in members if member.account_id != account_id), default=0)


def preview(message, person):
    """A message as shown in the list of conversations or above a reply."""
    hidden = bool(message.deleted_at)
    return {'id': message.pk, 'body': '' if hidden else message.body, 'deleted': hidden,
            'imageCount': 0 if hidden else message.image_count, 'voice': None if hidden else voices.describe(message),
            'file': None if hidden else files.describe(message), 'sender': message.sender_name,
            'isMine': message.account_id == person.account_id}


def describe(threads, person, directory):
    """The conversations this person may open now, with unread counts and last messages."""
    directory.preload(threads)
    visible = []
    for thread in threads:
        try:
            visible.append((thread, directory.participants(thread, person)))
        except AccessError:
            continue
    ids = [thread.pk for thread, _ in visible]
    unread = unread_counts(ids, person)
    cursors = list(ReadCursor.objects.filter(thread_id__in=ids).values_list('thread_id', 'account_id', 'message_id', 'muted', 'favourite'))
    marks = {(thread, account): message for thread, account, message, *_ in cursors}
    own = {thread: (muted, favourite) for thread, account, _, muted, favourite in cursors if account == person.account_id}
    blocks = blocks_for(person) if any(thread.kind == Thread.PEER for thread, _ in visible) else ()
    latest = Message.objects.in_bulk([thread.last_message_id for thread, _ in visible if thread.last_message_id])
    result = []
    for thread, members in visible:
        muted, favourite = own.get(thread.pk, (False, False))
        last = latest.get(thread.last_message_id)
        item = {
            'id': str(thread.pk), 'kind': thread.kind,
            'name': (directory.group_names([thread.group_id])[thread.group_id] if thread.kind == Thread.GROUP
                     else next(member.name for member in members if member.account_id != person.account_id)),
            'unread': unread.get(thread.pk, 0), 'updatedAt': thread.updated_at.isoformat(),
            'lastMessage': {**preview(last, person), 'createdAt': last.created_at.isoformat()} if last else None,
            'seenThrough': seen_through(thread, members, marks, person.account_id), 'muted': muted, 'favourite': favourite,
        }
        if thread.kind == Thread.GROUP:
            item['groupId'] = thread.group_id
        if thread.kind == Thread.COACH and person.kind == COACH:
            item['recipientId'] = str(thread.learner_a)
        item['canSend'] = True
        if thread.kind == Thread.PEER:
            other = thread.learner_b if thread.learner_a == person.subject_id else thread.learner_a
            item['recipientId'] = str(other)
            item['blockedByMe'] = (person.subject_id, other) in blocks
            item['canSend'] = not item['blockedByMe'] and (other, person.subject_id) not in blocks
        result.append(item)
    return result


def open_thread(person, directory, data):
    kind = data['kind']
    if kind == Thread.GROUP:
        only(data, 'kind', 'groupId')
        group = own_group(person, directory, data)
        return Thread(kind=kind, key=f'group:{group}', group_id=group)
    if kind == Thread.PEER:
        only(data, 'kind', 'recipientId')
        if person.kind != LEARNER:
            raise AccessError()
        other = directory.learner(number(data['recipientId']))
        if not person.group_id or other.group_id != person.group_id or other.subject_id == person.subject_id:
            raise AccessError()
        first, second = sorted([person.subject_id, other.subject_id])
        return Thread(kind=kind, key=f'peer:{person.group_id}:{first}:{second}', group_id=person.group_id,
                      learner_a=first, learner_b=second)
    if kind == Thread.COACH:
        only(data, 'kind', *(['recipientId'] if person.kind == COACH else []))
        learner = person if person.kind == LEARNER else directory.learner(number(data['recipientId']))
        coach = (directory.coach_for(learner) if person.kind == LEARNER
                 else directory.coaches([learner.coach_email]).get(learner.coach_email))
        if coach is None or (person.kind == COACH and coach.account_id != person.account_id):
            raise AccessError()
        return Thread(kind=kind, key=f'coach:{learner.subject_id}:{coach.subject_id}',
                      learner_a=learner.subject_id, coach_id=coach.subject_id)
    raise ValueError


@endpoint('GET', 'POST')
def threads(request, person, directory):
    if request.method == 'POST':
        wanted = open_thread(person, directory, read_json(request))
        thread, _ = Thread.objects.get_or_create(key=wanted.key, defaults={
            name: getattr(wanted, name) for name in ('kind', 'group_id', 'learner_a', 'learner_b', 'coach_id')})
        found = describe([thread], person, directory)
        if not found:
            raise AccessError()
        return JsonResponse(found[0])
    groups = Q(kind=Thread.GROUP, group_id__in=directory.group_ids(person))
    if person.kind == COACH:
        mine = groups | Q(kind=Thread.COACH, coach_id=person.subject_id,
                          learner_a__in=[learner.subject_id for learner in directory.assigned(person)])
    else:
        mine = groups | Q(kind=Thread.COACH, learner_a=person.subject_id)
        if person.group_id:
            mine |= Q(kind=Thread.PEER, group_id=person.group_id) & (
                Q(learner_a=person.subject_id) | Q(learner_b=person.subject_id))
    return JsonResponse({'threads': describe(list(Thread.objects.filter(mine).order_by('-updated_at', 'pk')), person, directory)})


def thread_for(thread_id, person, directory):
    # A missing conversation and somebody else's look the same to the caller.
    thread = Thread.objects.filter(pk=thread_id).first()
    if thread is None:
        raise AccessError()
    directory.participants(thread, person)
    return thread


def related(rows):
    """What these messages need besides themselves, by message id: the ones they answer, pictures, reactions and senders' photos."""
    return (Message.objects.in_bulk({row.reply_to_id for row in rows if row.reply_to_id}),
            images.for_messages([row for row in rows if not row.deleted_at]),
            reactions_to([row for row in rows if not row.deleted_at]),
            photos.ids({f'person:{row.account_id}' for row in rows}))


def reactions_to(rows):
    found = {}
    ids = [row.pk for row in rows if row.reactions_version]
    for reaction in Reaction.objects.filter(message_id__in=ids).order_by('pk') if ids else ():
        found.setdefault(reaction.message_id, []).append(reaction)
    return found


def reactions_data(rows, person):
    """Most used first. ``names`` leaves out the person asking, whose own is ``mine``."""
    by_emoji = {}
    for row in rows:
        by_emoji.setdefault(row.emoji, []).append(row)
    return [{'emoji': emoji, 'count': len(chosen), 'mine': any(row.account_id == person.account_id for row in chosen),
             'names': [row.name for row in chosen if row.account_id != person.account_id]}
            for emoji, chosen in sorted(by_emoji.items(), key=lambda item: -len(item[1]))]


def message_data(message, person, related):
    quoted, pictures, reactions, faces = related
    mine, hidden = message.account_id == person.account_id, bool(message.deleted_at)
    answered = None if hidden else quoted.get(message.reply_to_id)
    if answered:
        answered = preview(answered, person)
        answered['body'] = answered['body'][:QUOTE_LENGTH]
    return {'id': message.pk, 'body': '' if hidden else message.body, 'deleted': hidden,
            'images': pictures.get(message.pk, []), 'voice': None if hidden else voices.describe(message),
            'file': None if hidden else files.describe(message), 'sender': message.sender_name,
            'senderRole': message.sender_role, 'senderPhoto': faces.get(f'person:{message.account_id}'), 'isMine': mine, 'createdAt': message.created_at.isoformat(),
            # Lets the sender match a message to the one still waiting on their screen.
            'clientId': str(message.client_id) if mine else None, 'replyTo': answered,
            'reactions': reactions_data(reactions.get(message.pk, ()), person), 'reactionsVersion': message.reactions_version}


def is_blocked(thread):
    return thread.kind == Thread.PEER and Block.objects.filter(
        Q(blocker_id=thread.learner_a, blocked_id=thread.learner_b)
        | Q(blocker_id=thread.learner_b, blocked_id=thread.learner_a)).exists()


def sending_too_fast(person):
    return Message.objects.filter(account_id=person.account_id,
                                  created_at__gt=timezone.now() - timedelta(minutes=1)).count() >= SENDS_PER_MINUTE


TOO_FAST = 'Please wait a minute before sending another message.'


def send(thread, person, text, client_id, reply_to, digests=(), pictures=(), single=None):
    """``single``: the fields of a voice message or a document."""
    with transaction.atomic():
        # One account's sends take turns, so parallel requests cannot pass the limit together.
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, hashint8(%s))', [SEND_LOCK, person.account_id])
        # Sends in one conversation take turns too, which keeps message ids in reading order.
        thread = Thread.objects.select_for_update().get(pk=thread.pk)
        # Access may have changed since the request started. Look it up again.
        members = Directory().participants(thread, person)
        saved = Message.objects.filter(account_id=person.account_id, client_id=client_id).first()
        if saved:
            single_digest = saved.voice_digest or saved.file_digest
            sent = [single_digest] if single_digest else list(saved.images.order_by('position').values_list('digest', flat=True)) if saved.image_count else []
            if (saved.thread_id, saved.body, saved.reply_to_id, sent) != (thread.pk, text, reply_to, list(digests)):
                return error('This send reference was already used for a different message.', 409)
            return JsonResponse(message_data(saved, person, related([saved])))
        if is_blocked(thread):
            return error('Messages cannot be sent in this conversation.', 403)
        if sending_too_fast(person):
            return error(TOO_FAST, 429)
        if reply_to is not None and not thread.messages.filter(pk=reply_to).exists():
            raise ValueError
        saved = Message.objects.create(thread=thread, account_id=person.account_id, client_id=client_id, body=text,
                                       reply_to_id=reply_to, image_count=len(pictures), **(single or {}), sender_name=person.name, sender_role=person.kind)
        for picture in pictures:
            picture.message = saved
        Attachment.objects.bulk_create(pictures)
        previous = thread.last_message_id
        thread.last_message_id, thread.updated_at = saved.pk, saved.created_at
        thread.save(update_fields=['last_message_id', 'updated_at'])
    extra = related([saved])
    # previousId lets a client notice that it missed one and fetch it.
    realtime.announce(members, lambda member: {
        'type': 'message', 'threadId': str(thread.pk), 'previousId': previous, 'message': message_data(saved, member, extra)})
    return JsonResponse(message_data(saved, person, extra), status=201)


def send_files(pictures, recording, document, thread, person, text, client_id, reply_to):
    """Pictures, one voice recording or one document."""
    kind = files if document else voices if recording else images
    contents = images.read(pictures) if kind is images else [kind.read(document or recording)]
    details = (thread, person, text, client_id, reply_to, [images.digest(content) for content in contents])
    if Message.objects.filter(account_id=person.account_id, client_id=client_id).exists():
        return send(*details)  # a repeat: nothing to store
    if sending_too_fast(person):
        return error(TOO_FAST, 429)
    # Stored first, so a message never appears without its files.
    sent = None
    if document:
        stored = files.store(thread.pk, contents[0], document.name)
    else:
        stored = kind.store(thread.pk, contents[0] if recording else contents)
    try:
        sent = send(*details, **{'pictures' if kind is images else 'single': stored})
        return sent
    finally:
        if sent is None or sent.status_code != 201:
            kind.discard(thread.pk, stored)


def read_message(request):
    """The fields, pictures, voice recording and document: JSON, or a form when there are files."""
    if request.content_type != 'multipart/form-data':
        return read_json(request), [], None, None
    if number(request.META.get('CONTENT_LENGTH') or 0) > MAX_UPLOAD_BYTES:
        raise AccessError('These files are too large to send together.', 400)
    only(request.FILES, 'images', 'voice', 'file')
    pictures, recordings = request.FILES.getlist('images'), request.FILES.getlist('voice')
    documents = request.FILES.getlist('file')
    if len(documents) > 1 or (documents and (pictures or recordings)):
        raise ValueError  # one document, with or without text
    if len(recordings) > 1 or (recordings and (pictures or request.POST.get('body'))):
        raise ValueError  # a voice message is on its own
    return request.POST.dict(), pictures, recordings[0] if recordings else None, documents[0] if documents else None


@endpoint('GET', 'POST')
def messages(request, person, directory, thread_id):
    thread = thread_for(thread_id, person, directory)
    if request.method == 'POST':
        data, pictures, recording, document = read_message(request)
        uploads = pictures or recording or document
        only(data, 'body', 'clientId', 'replyTo')
        text, reply_to = data.get('body', '') if uploads else data['body'], data.get('replyTo')
        if (not isinstance(text, str) or len(text) > MAX_BODY or '\x00' in text
                or not (text.strip() or uploads)):
            raise ValueError
        details = (thread, person, text.strip(), uuid.UUID(str(data['clientId'])), None if reply_to is None else number(reply_to))
        return send_files(pictures, recording, document, *details) if uploads else send(*details)
    before = number(request.GET.get('before') or 0)
    rows = thread.messages.order_by('-id')
    if before:
        rows = rows.filter(id__lt=before)
    through = number(request.GET.get('through') or 0)
    size = max(PAGE_SIZE, min(LONG_PAGE, rows.filter(id__gte=through).count() + ABOVE)) if through else PAGE_SIZE
    rows = list(rows[:size + 1])
    more, rows = len(rows) > size, rows[:size]
    extra = related(rows)
    return JsonResponse({'messages': [message_data(message, person, extra) for message in reversed(rows)],
                         'before': rows[-1].pk if more else None})


@endpoint('POST')
def search(request, person, directory, thread_id):
    """Messages with these words, newest first. A POST, so the words stay out of the request logs."""
    thread = thread_for(thread_id, person, directory)
    data = read_json(request)
    only(data, 'text', 'before')
    text = data['text']
    if not isinstance(text, str) or not 2 <= len(text.strip()) <= 100 or '\x00' in text:
        raise ValueError
    rows = thread.messages.filter(Q(body__icontains=text.strip()) | Q(file_name__icontains=text.strip()), deleted_at=None).order_by('-id')
    if data.get('before') is not None:
        rows = rows.filter(id__lt=number(data['before']))
    rows = list(rows[:PAGE_SIZE + 1])
    more, rows = len(rows) > PAGE_SIZE, rows[:PAGE_SIZE]
    return JsonResponse({'messages': [{**preview(row, person), 'createdAt': row.created_at.isoformat()} for row in rows],
                         'before': rows[-1].pk if more else None})


@endpoint('GET')
def image(request, person, directory, image_id):
    found = Attachment.objects.select_related('message').filter(pk=image_id, message__deleted_at=None).first()
    if found is None:
        raise AccessError()
    thread_for(found.message.thread_id, person, directory)
    return images.respond(found, request.GET.get('size') == 'small', cache=True)


@endpoint('GET')
def voice(request, person, directory, message_id):
    found = Message.objects.filter(pk=message_id, deleted_at=None, voice_id__isnull=False).first()
    if found is None:
        raise AccessError()
    thread_for(found.thread_id, person, directory)
    return voices.respond(found, cache=True)


@endpoint('GET')
def file(request, person, directory, message_id):
    found = Message.objects.filter(pk=message_id, deleted_at=None, file_id__isnull=False).first()
    if found is None:
        raise AccessError()
    thread_for(found.thread_id, person, directory)
    return files.respond(found)


@endpoint('DELETE')
def delete(request, person, directory, message_id):
    """Hide the sender's own recent message from everyone. The row and its text are kept."""
    with transaction.atomic():
        message = Message.objects.select_for_update().filter(pk=message_id, account_id=person.account_id).first()
        if message is None:  # a missing message and somebody else's look the same
            raise AccessError()
        thread = thread_for(message.thread_id, person, directory)
        first = message.deleted_at is None
        if first:
            if message.created_at < timezone.now() - DELETE_WITHIN:
                return error('This message is too old to delete.', 409)
            message.deleted_at = timezone.now()
            message.save(update_fields=['deleted_at'])
    if first:
        realtime.announce(directory.participants(thread, person), lambda member: {
            'type': 'deleted', 'threadId': str(thread.pk), 'messageId': message.pk})
    return JsonResponse(message_data(message, person, related([message])))


def reacting_too_fast(person):
    # Kept in each server process, so the true limit is a little higher. It only has to stop a flood.
    key = f'messaging:reactions:{person.account_id}'
    cache.add(key, 0, 60)
    try:
        return cache.incr(key) > REACTIONS_PER_MINUTE
    except ValueError:  # it ran out between the two
        return False


@endpoint('POST')
def react(request, person, directory, message_id):
    """Set, change or (with null) take back this person's one reaction to a message."""
    data = read_json(request)
    only(data, 'emoji')
    emoji = data['emoji']
    if emoji is not None and emoji not in REACTIONS:
        raise ValueError
    if reacting_too_fast(person):
        return error('Please wait a minute before reacting again.', 429)
    with transaction.atomic():
        message = Message.objects.select_for_update().filter(pk=message_id).first()
        if message is None:
            raise AccessError()
        thread = thread_for(message.thread_id, person, directory)
        if emoji and message.deleted_at:
            return error('This message was deleted.', 409)
        if emoji and is_blocked(thread):
            return error('Messages cannot be sent in this conversation.', 403)
        mine = message.reactions.filter(account_id=person.account_id).first()
        changed = emoji != (mine.emoji if mine else None)
        if changed:
            if mine:
                mine.delete()
            if emoji:
                Reaction.objects.create(message=message, account_id=person.account_id, name=person.name, emoji=emoji)
            message.reactions_version += 1
            message.save(update_fields=['reactions_version'])
        rows = [] if message.deleted_at else list(message.reactions.order_by('pk'))
    described = lambda member: {'reactions': reactions_data(rows, member), 'reactionsVersion': message.reactions_version}
    if changed and not message.deleted_at:
        realtime.announce(directory.participants(thread, person), lambda member: {
            'type': 'reaction', 'threadId': str(thread.pk), 'messageId': message.pk, **described(member)})
    return JsonResponse(described(person))


def announce_read(thread, members, person, before, through):
    """Tell the people whose own messages have now been read by everyone else.

    In a group that is only when the last person reads, not once for every reader.
    """
    if not realtime.enabled():
        return
    now = read_marks([thread.pk])
    then = {**now, (thread.pk, person.account_id): before}
    seen = {member.account_id: seen_through(thread, members, now, member.account_id) for member in members
            if seen_through(thread, members, now, member.account_id) > seen_through(thread, members, then, member.account_id)}
    # The reader's own mark was the lowest, so what is newly seen lies between the two.
    senders = set(thread.messages.filter(account_id__in=seen, pk__gt=before, pk__lte=through)
                  .values_list('account_id', flat=True).distinct()) if seen else set()
    realtime.announce([member for member in members if member.account_id in senders], lambda member: {
        'type': 'read', 'threadId': str(thread.pk), 'seenThrough': seen[member.account_id]})


@endpoint('POST')
def read(request, person, directory, thread_id):
    thread = thread_for(thread_id, person, directory)
    data = read_json(request)
    only(data, 'messageId')
    value = number(data['messageId'])
    if not thread.messages.filter(pk=value).exists():
        raise ValueError
    with transaction.atomic():
        ReadCursor.objects.get_or_create(thread=thread, account_id=person.account_id)
        cursor = ReadCursor.objects.select_for_update().get(thread=thread, account_id=person.account_id)
        before = cursor.message_id
        if value > before:  # a late request must not mark newer messages unread
            cursor.message_id = value
            cursor.save(update_fields=['message_id'])
    if value > before:
        announce_read(thread, directory.participants(thread, person), person, before, value)
    return JsonResponse({'readThrough': cursor.message_id})


def keep_choice(request, person, directory, thread_id, name):
    """Something a person chose about a conversation, for themselves only."""
    thread = thread_for(thread_id, person, directory)
    data = read_json(request)
    only(data, name)
    if not isinstance(data[name], bool):
        raise ValueError
    ReadCursor.objects.update_or_create(thread=thread, account_id=person.account_id, defaults={name: data[name]})
    return JsonResponse({name: data[name]})


@endpoint('POST')
def mute(request, person, directory, thread_id):
    return keep_choice(request, person, directory, thread_id, 'muted')


@endpoint('POST')
def favourite(request, person, directory, thread_id):
    return keep_choice(request, person, directory, thread_id, 'favourite')
