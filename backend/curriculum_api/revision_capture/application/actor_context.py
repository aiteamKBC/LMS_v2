"""The actor and audit context of the current thread: who is writing, what kind of write, from which source.

Moved from curriculum_api/versioning.py unchanged.
"""
import logging
import threading

from curriculum_api.revision_capture.domain.capture_rules import (
    ACTOR_SYSTEM,
    ACTOR_TYPES,
    ACTOR_USER,
    NO_ACTOR,
    SOURCES,
    SYSTEM_ACTOR_NAME,
)
from curriculum_api.versioning import clean, safe_metadata

logger = logging.getLogger('curriculum_api.versioning')


_local = threading.local()


def set_actor(account):
    if account is None:
        _local.actor = None
        return
    _local.actor = account_actor(account)


def account_actor(account):
    """A signed-in account as the two fields history stores."""
    if account is None:
        return dict(NO_ACTOR)
    if isinstance(account, dict):
        email = clean(account.get('email'))
        return {'email': email, 'name': clean(account.get('name')) or email}
    email = clean(getattr(account, 'email', ''))
    return {'email': email, 'name': clean(getattr(account, 'display_name', '')) or email}


def current_actor():
    return getattr(_local, 'actor', None) or dict(NO_ACTOR)


def actor_type():
    """The declared actor kind, or the honest reading of the request.

    Never guessed from the row: a curriculum table has no author column, so with
    nothing declared the only thing that can distinguish a person from a
    scheduled job is whether the request that reached the write helper carried a
    session.
    """
    declared = clean(current_context().get('actor_type'))
    if declared in ACTOR_TYPES:
        return declared
    return ACTOR_USER if current_actor()['email'] else ACTOR_SYSTEM


def attribute(kind, signed_in, declared_trigger=None):
    """Who to record as the actor, and who to record as having triggered them.

    Three shapes, and the difference between them is the whole point of the
    distinction:

    * a person edits something -- the actor is the person, nothing triggered it;
    * the system works something out inside a person's request -- the actor is
      ``System`` and the person is the trigger, so the trail can say a date moved
      *because of* what they did without claiming they typed it;
    * a scheduled run -- the actor is ``System`` and nothing triggered it,
      because there is no person to name and guessing one would be a lie.

    A signed-in account is used as the trigger when none was declared, because
    it is a fact about the request rather than an inference.
    """
    signed_in = signed_in or dict(NO_ACTOR)
    if kind == ACTOR_USER:
        return dict(signed_in), dict(NO_ACTOR)
    trigger = account_actor(declared_trigger) if declared_trigger is not None else dict(signed_in)
    return {'email': '', 'name': SYSTEM_ACTOR_NAME}, trigger


def current_context():
    return getattr(_local, 'audit_context', None) or {}


def discard_context():
    _local.audit_context = {}


class audit_context(object):
    """Say what kind of write the block inside is, for history to record.

        with audit_context(actor_type='system', triggered_by=request.login_account,
                           source='recalculation',
                           metadata={'reason': 'module_schedule_recalculation'}):
            recalculate_module_dates(...)

    Every field is optional and only the ones named are changed, so nesting is
    safe: an import running inside a request relabels the source without losing
    the person the request belongs to, and leaving the block restores exactly
    what was there before -- including "nothing".

    ``metadata`` merges rather than replaces, so an outer block can state the
    batch and an inner one the row without either erasing the other.

    Never leaks between requests: ``ActorMiddleware`` clears the whole context on
    the way in, and a management command runs on its own thread.
    """

    def __init__(self, *, actor_type='', triggered_by=None, source='', metadata=None, action='', reason=''):
        self.changes = {}
        kind = clean(actor_type)
        if kind:
            # An unrecognised kind is dropped rather than stored: a column of
            # invented actor kinds is worse than one honest default.
            if kind not in ACTOR_TYPES:
                logger.warning('Ignoring unknown audit actor_type %r.', kind)
            else:
                self.changes['actor_type'] = kind
        label = clean(source)
        if label:
            if label not in SOURCES:
                logger.warning('Ignoring unknown audit source %r.', label)
            else:
                self.changes['source'] = label
        if action:
            self.changes['action'] = clean(action)[:16]
        if reason:
            self.changes['reason'] = clean(reason)
        if triggered_by is not None:
            self.changes['triggered_by'] = account_actor(triggered_by)
        self.metadata = safe_metadata(metadata)
        self.previous = None

    def __enter__(self):
        self.previous = current_context()
        merged = dict(self.previous)
        merged.update(self.changes)
        if self.metadata:
            merged['metadata'] = {**(self.previous.get('metadata') or {}), **self.metadata}
        _local.audit_context = merged
        return self

    def __exit__(self, *exc):
        _local.audit_context = self.previous or {}
        return False


def set_source(value):
    """Set the source outside a block. Used by the middleware for the request."""
    label = clean(value)[:32]
    context = dict(current_context())
    if label:
        context['source'] = label
    else:
        context.pop('source', None)
    _local.audit_context = context


def current_source():
    return clean(current_context().get('source'))


class source(audit_context):
    """``audit_context(source=...)`` under the name the write helpers already use."""

    def __init__(self, label):
        super().__init__(source=label)
