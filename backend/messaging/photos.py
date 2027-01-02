"""Pictures of people and groups in the chat.

A person adds their own, knowing that their group and coach will see it. The
photo on a learner's LMS profile is separate and never shown here: only the
learner and staff may see that one. A group's picture is chosen by its coaches.

Stored with the pictures in messages. Each change gets a new id, so a picture can be
kept by a browser and its replacement still appears.
"""
import logging
import uuid

from azure.core.exceptions import AzureError, ResourceNotFoundError
from django.core.cache import cache
from django.db import DatabaseError, transaction
from django.http import HttpResponse
from django.utils import timezone

from learner_api.profile_photo import normalize_photo

from . import images
from .members import LEARNER, AccessError
from .models import Photo

logger = logging.getLogger(__name__)

CHANGES_PER_HOUR = 20


def person_key(person):
    return f'person:{person.account_id}'


def group_key(group):
    return f'group:{group}'


def ids(keys):
    """The current picture of each of these that has one, by key."""
    return {key: str(value) for key, value in Photo.objects.filter(pk__in=set(keys)).values_list('key', 'photo_id')}


def _name(photo_id):
    return f'photos/{photo_id}.jpg'


def _remove(photo_id):
    try:
        images._remove(_name(photo_id))
    except ResourceNotFoundError:
        pass
    except (AzureError, OSError):
        logger.warning('An unused chat photo could not be removed.')


def _check_rate(person):
    limit = f'messaging:photo:{person.account_id}'
    cache.add(limit, 0, 3600)
    try:
        if cache.incr(limit) > CHANGES_PER_HOUR:
            raise AccessError('Please wait before changing the photo again.', 429)
    except ValueError:  # it expired in between
        pass


def change(person, key, upload):
    if not images.evidence_storage.azure_configured():
        raise AccessError('Photos cannot be saved at the moment.', 503)
    _check_rate(person)
    try:
        content = normalize_photo(upload)  # drawn again at 512 x 512, without its hidden details
    except ValueError as exc:
        raise AccessError(str(exc), 400) from exc
    new = uuid.uuid4()
    try:
        images._save(_name(new), content)
    except (AzureError, OSError) as exc:
        logger.exception('A chat photo could not be stored.')
        raise AccessError('Photos cannot be saved at the moment. Please try again.', 503) from exc
    try:
        with transaction.atomic():
            old = Photo.objects.select_for_update().filter(pk=key).values_list('photo_id', flat=True).first()
            Photo.objects.update_or_create(key=key, defaults={'photo_id': new, 'changed_by': person.account_id, 'changed_at': timezone.now()})
    except DatabaseError:
        _remove(new)
        raise
    if old:
        _remove(old)
    return str(new)


def remove(key):
    with transaction.atomic():
        old = Photo.objects.select_for_update().filter(pk=key).first()
        if old:
            photo_id = old.photo_id
            old.delete()
    if old:
        _remove(photo_id)


def _may_see(person, directory, key):
    kind, _, value = key.partition(':')
    groups = directory.group_ids(person)
    if kind == 'group':
        return value in groups
    people = [person, *directory.peers(person), *(member for members in directory.groups(groups).values() for member in members)]
    if person.kind == LEARNER:
        people += directory.coaches([person.coach_email]).values()
    return value in {str(member.account_id) for member in people}


def respond(person, directory, photo_id):
    found = Photo.objects.filter(photo_id=photo_id).first()
    if found is None or not _may_see(person, directory, found.key):
        raise AccessError('This photo is not available.')
    try:
        content = images._load(_name(photo_id))
    except (AzureError, OSError) as exc:
        logger.warning('A chat photo could not be loaded.')
        raise AccessError('This photo cannot be loaded at the moment.', 503) from exc
    response = HttpResponse(content, content_type='image/jpeg')
    response['X-Content-Type-Options'] = 'nosniff'
    response['Cache-Control'] = 'private, max-age=86400, immutable'
    return response
