"""Build one revision from a buffered row, and fold a person's rapid saves into the revision they continue.

Moved from curriculum_api/versioning.py unchanged.
"""
import json
import logging
from datetime import datetime, timedelta, timezone

from curriculum_api.reporting.domain.revision_contracts import (
    CONTEXT_KEY,
    DECLARABLE_ACTIONS,
    REVISIONS_TABLE,
    VERSIONS_TABLE,
)
from curriculum_api.revision_capture.domain.capture_rules import (
    ACTOR_USER,
    MERGEABLE_ACTIONS,
    MERGE_WINDOW,
    NO_ACTOR,
)
from curriculum_api.revision_capture.infrastructure.revision_store import version_label_for
from curriculum_api.versioning import (
    as_dict,
    as_list,
    clean,
    context_for,
    diff_snapshots,
    entity_facts,
    file_metadata,
    logged_view,
    looks_newly_created,
    merge_changes,
    metadata_columns_available,
    qualified,
    resolve_action,
    safe_metadata,
    strip_context,
)
from django.db import connection, transaction

logger = logging.getLogger('curriculum_api.versioning')


def build_revision(entity_type, item, previous_by_id, ancestry):
    """One buffered entity as a revision row, or None when nothing changed."""
    actor = item['actor']
    kind = item['actor_type']
    entity_id = item['entity_id']
    snapshot = dict(item['snapshot'])
    previous = previous_by_id.get(entity_id)
    actual_before = item.get('before_snapshot')
    previous_snapshot = logged_view(
        entity_type, actual_before if actual_before is not None else (previous or {}).get('snapshot') or {},
    )
    has_before = actual_before is not None or previous is not None
    context = context_for(entity_type, snapshot, ancestry)
    if context:
        snapshot[CONTEXT_KEY] = context

    if item['deleted']:
        # A destroyed row has no "after". The snapshot is what it held, and the
        # action says the record is gone -- which is the whole point of taking
        # the snapshot before the statement rather than looking for the row
        # afterwards and finding nothing.
        changes = diff_snapshots(previous_snapshot, snapshot) if previous else []
        action = 'deleted'
    else:
        if has_before and strip_context(previous_snapshot) == strip_context(snapshot):
            return None  # nothing actually changed
        # A create has no "before", so it has no changed fields. Diffing the new
        # record against nothing listed every column it happens to hold as having
        # moved from empty, which reads as fourteen edits to a record that was
        # simply made. The snapshot is the whole answer to what was created.
        changes = diff_snapshots(previous_snapshot, snapshot) if has_before else []
        action = resolve_action(entity_type, snapshot, previous or ({'snapshot': previous_snapshot} if has_before else None), changes)
        # A record that existed before history did must not be reported as
        # having been created now. Its first revision says so honestly: this is
        # the state it was found in, not the moment it came into being. The row
        # itself is the only witness -- a record saved once has `updated_at`
        # equal to its `created_at`, which is the same rule the older derived
        # trail uses to tell a create from an edit.
        if action == 'created' and not looks_newly_created(item):
            action = 'recorded'
        # A declared action names the business event the write was part of, and
        # only for events the row cannot show by itself. It never overrides a
        # create, an archive or a restore: those are facts about the row, and a
        # caller that could talk over them could hide a deletion behind "file
        # replaced".
        declared = clean(item.get('action_override'))
        if declared in DECLARABLE_ACTIONS and action == 'updated':
            action = declared
        # Only ignored keys moved (an edit stamp, a Teams id): nothing to say.
        if action == 'updated' and not changes:
            return None

    reason = clean(item['reason'] or snapshot.get('deleted_by'))
    source = clean(item['source'])
    triggered_by = item.get('triggered_by') or dict(NO_ACTOR)
    # Whatever the caller declared, plus what the row itself says about a file
    # it gained or lost. The row wins on the keys it owns: it is evidence, and
    # the declaration is a claim.
    metadata = {**(item.get('metadata') or {}), **file_metadata(action, snapshot, previous_snapshot)}
    if not metadata_columns_available():
        # Before the owner runs the Phase 2 SQL there are no columns for any of
        # this, so it rides in `reason` the way it always did: the handler code
        # with tagged pairs after it. `quality.py` reads the columns first and
        # falls back to parsing this, so both shapes are legible to one reader
        # and no row has to be rewritten when the columns arrive.
        tags = [f'source={source}'] if source else []
        if kind != ACTOR_USER:
            tags.append(f'actor={kind}')
        if triggered_by['email']:
            tags.append(f'by={triggered_by["email"]}')
        if tags:
            reason = '; '.join([reason] + tags) if reason else '; '.join(tags)

    return {
        'entity_type': entity_type,
        'entity_id': entity_id,
        'revision_no': int(previous.get('revision_no') or 0) + 1 if previous else 1,
        'action': action,
        'snapshot': snapshot,
        'changed_fields': changes,
        'actor_email': actor['email'],
        'actor_name': actor['name'],
        'reason': reason[:255],
        'actor_type': kind,
        'triggered_by_email': triggered_by['email'][:255],
        'triggered_by_name': triggered_by['name'][:255],
        'source': source[:64],
        'metadata': metadata,
        'previous': previous,
        'actor': actor,
        **entity_facts(entity_type, snapshot),
    }


def _aware(stamp):
    if not isinstance(stamp, datetime):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def burst_target(entry, now):
    """The revision this save extends, when it is the same person editing on."""
    previous = entry.get('previous')
    if not previous or entry.get('action') not in MERGEABLE_ACTIONS:
        return None
    if clean(previous.get('action')) not in MERGEABLE_ACTIONS:
        return None
    email = clean(entry.get('actor_email')).lower()
    if not email or email != clean(previous.get('actor_email')).lower():
        return None
    stamp = _aware(previous.get('created_at'))
    if stamp is None or not timedelta(0) <= now - stamp <= MERGE_WINDOW:
        return None
    # A save that names a new version is a line of its own.
    if version_label_for(entry['entity_type'], entry):
        return None
    return previous


def merge_bursts(pending):
    """Fold saves into the revision they continue. Returns the folded entries' ids.

    Never raises: a save that cannot be folded is simply inserted as its own line.
    """
    now = datetime.now(timezone.utc)
    candidates = [(entry, burst_target(entry, now)) for entry in pending]
    candidates = [(entry, previous) for entry, previous in candidates if previous is not None]
    if not candidates:
        return set()
    folded = set()
    try:
        with transaction.atomic():
            ids = [previous['id'] for _, previous in candidates]
            with connection.cursor() as cursor:
                # A revision a named version points at is frozen.
                cursor.execute(
                    f'select revision_id from {qualified(VERSIONS_TABLE)} '
                    f'where revision_id in ({", ".join(["%s"] * len(ids))})',
                    ids,
                )
                pinned = {row[0] for row in cursor.fetchall()}
                with_metadata = metadata_columns_available()
                for entry, previous in candidates:
                    if previous['id'] in pinned:
                        continue
                    changes = merge_changes(as_list(previous.get('changed_fields')), entry['changed_fields'])
                    sets = ['snapshot = %s', 'changed_fields = %s', 'title = %s', 'content_status = %s']
                    params = [
                        json.dumps(entry['snapshot'], ensure_ascii=False),
                        json.dumps(changes, ensure_ascii=False),
                        entry.get('title'), entry.get('content_status'),
                    ]
                    if with_metadata:
                        earlier = as_dict(previous.get('metadata'))
                        metadata = safe_metadata({
                            **entry.get('metadata', {}), **earlier,
                            'merged_saves': int(earlier.get('merged_saves') or 1) + 1,
                            'last_saved_at': now.isoformat(),
                        })
                        sets.append('metadata = %s')
                        params.append(json.dumps(metadata, ensure_ascii=False))
                    cursor.execute(
                        f'update {qualified(REVISIONS_TABLE)} set {", ".join(sets)} where id = %s',
                        [*params, previous['id']],
                    )
                    if cursor.rowcount:
                        folded.add(id(entry))
    except Exception:
        logger.warning('Could not fold a burst of saves into one revision.', exc_info=True)
        return set()
    return folded
