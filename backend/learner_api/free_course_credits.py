"""FC-H03 credit commands and read projection; deliberately not wired to APIs.

Internal callers must authorize the canonical learner and actor before calling.
No attempt/completion hooks, policy defaults, legacy fallback or reporting writes.
"""
import hashlib
import json
from uuid import UUID, uuid4

from django.db import connections, transaction
from django.utils import timezone


class CreditConflict(ValueError):
    """Stale version, conflicting replay, or incompatible source identity."""


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def _object(value):
    return json.loads(value) if isinstance(value, str) else value


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('Nonempty identity and decision provenance required')
    return value


def _seconds(value):
    if value is not None and (type(value) is not int or not 0 <= value <= 9223372036854775807):
        raise ValueError('Duration must be unknown or a nonnegative integer of seconds')
    return value


SOURCE_FIELDS = frozenset({'namespace', 'source_relation', 'source_key', 'fingerprint',
                           'evidence_role', 'capture_ref', 'progress_id', 'activity_source_id', 'attempt_id'})
IMPORT_FIELDS = frozenset({'free_course_ref', 'free_component_ref', 'historical_component_ref',
                           'policy_version_id', 'actual_seconds', 'acceptance_status', 'basis',
                           'occurred_at', 'occurred_started_at', 'occurred_ended_at', 'sources'})


def write_credit(*, learner_id, credit_key, command_key, expected_version,
                 operation, actor_ref, reason, payload, database='enrolment'):
    """One atomic command. Version 0 creates; every state change increments it.

Identical command retries return their original result, even after later edits.
An identical import under a new command key returns the current credit unchanged.
Proposals/rejections append audit only; approval requires the proposal's original
version, so intervening corrections cannot be silently overwritten.
"""
    if type(learner_id) is not int or learner_id <= 0:
        raise ValueError('Canonical learner ID required')
    if type(expected_version) is not int or expected_version < 0:
        raise ValueError('Expected version required')
    for value in (credit_key, command_key, actor_ref, reason):
        _text(value)
    if not isinstance(payload, dict):
        raise ValueError('Command payload must be an object')
    allowed = {'import': IMPORT_FIELDS, 'correct': {'actual_seconds'},
               'propose': {'actual_seconds'}, 'decide': {'acceptance_status'},
               'archive': set(), 'approve_proposal': {'proposal_id'},
               'reject_proposal': {'proposal_id'}}
    if operation not in allowed or set(payload) - allowed[operation]:
        raise ValueError('Unsupported command or payload fields')
    if operation in ('correct', 'propose') and 'actual_seconds' not in payload:
        raise ValueError('Replacement duration must be explicit')
    if 'actual_seconds' in payload:
        _seconds(payload['actual_seconds'])
    if operation == 'decide' and payload.get('acceptance_status') not in ('pending', 'accepted', 'rejected'):
        raise ValueError('Explicit acceptance decision required')
    request_hash = hashlib.sha256(_json(dict(operation=operation, credit_key=credit_key,
        expected_version=expected_version, actor_ref=actor_ref, reason=reason, payload=payload)).encode()).hexdigest()
    with transaction.atomic(using=database):
        with connections[database].cursor() as c:
            # Commands for a learner serialize before checking aliases or idempotency.
            # No other domain uses this advisory-lock namespace.
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ['free-course-credit:'+str(learner_id)])
            c.execute('''SELECT request_hash,after_state,id FROM "Learner".free_course_credit_revisions
                WHERE learner_id=%s AND command_key=%s''', [learner_id, command_key])
            replay = c.fetchone()
            if replay:
                if replay[0] != request_hash:
                    raise CreditConflict('Command key already has a different request')
                return dict(credit=_object(replay[1]), revision_id=str(replay[2]), replayed=True)
            c.execute('''SELECT to_jsonb(c) FROM "Learner".free_course_credits c
                WHERE learner_id=%s AND credit_key=%s FOR UPDATE''', [learner_id, credit_key])
            row = c.fetchone()
            before = _object(row[0]) if row else None
            if before and operation == 'import':
                c.execute('''SELECT request_hash FROM "Learner".free_course_credit_revisions
                    WHERE credit_id=%s AND operation='import' AND applied''', [before['id']])
                original = c.fetchone()
                if original and original[0] == request_hash:
                    return dict(credit=before, revision_id=None, replayed=True)
                raise CreditConflict('Existing credit import differs; use an audited correction')
            if (before['version'] if before else 0) != expected_version:
                raise CreditConflict('Credit version changed')
            if (before is None) != (operation == 'import'):
                raise CreditConflict('Import creates a credit; other commands require one')
            if before and before['lifecycle_status'] == 'archived':
                raise CreditConflict('Archived credit cannot be reactivated or rewritten')
            credit_id = before['id'] if before else str(uuid4())
            proposal_id = None
            proposed = None
            applied = operation not in ('propose', 'reject_proposal')
            now = timezone.now()
            if operation == 'import':
                required = {'free_course_ref', 'policy_version_id', 'actual_seconds', 'acceptance_status', 'basis', 'sources'}
                if not required <= payload.keys() or payload['acceptance_status'] not in ('pending', 'accepted', 'rejected'):
                    raise ValueError('Explicit import identity, duration, decision, policy and sources required')
                sources = payload['sources']
                if not isinstance(sources, list) or not sources:
                    raise ValueError('Import requires source provenance')
                c.execute('''INSERT INTO "Learner".free_course_credits
                    (id,learner_id,credit_key,free_course_ref,free_component_ref,historical_component_ref,
                     actual_seconds,duration_state,acceptance_status,basis,policy_version_id,occurred_at,occurred_started_at,occurred_ended_at,
                     decided_by,decided_at,decision_reason,version)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,1)''',
                    [credit_id, learner_id, credit_key, payload['free_course_ref'], payload.get('free_component_ref'),
                     payload.get('historical_component_ref'), payload['actual_seconds'],
                     'unknown' if payload['actual_seconds'] is None else 'known', payload['acceptance_status'],
                     payload['basis'], payload['policy_version_id'], payload.get('occurred_at'),
                     payload.get('occurred_started_at'), payload.get('occurred_ended_at'), actor_ref, now, reason])
                for source in sources:
                    if not isinstance(source, dict) or set(source) - SOURCE_FIELDS:
                        raise ValueError('Unsupported source fields')
                    for key in ('namespace', 'source_relation', 'source_key', 'fingerprint', 'evidence_role', 'capture_ref'):
                        _text(source.get(key))
                    c.execute('''INSERT INTO "Learner".free_course_credit_sources
                        (id,credit_id,learner_id,namespace,source_relation,source_key,fingerprint,evidence_role,
                         capture_ref,progress_id,activity_source_id,attempt_id)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                        [str(uuid4()), credit_id, learner_id, *[source.get(k) for k in
                         ('namespace', 'source_relation', 'source_key', 'fingerprint', 'evidence_role',
                          'capture_ref', 'progress_id', 'activity_source_id', 'attempt_id')]])
            else:
                seconds, acceptance, lifecycle = before['actual_seconds'], before['acceptance_status'], before['lifecycle_status']
                if operation == 'correct':
                    seconds = payload['actual_seconds']
                elif operation == 'propose':
                    proposed = dict(actual_seconds=payload['actual_seconds'])
                elif operation == 'decide':
                    acceptance = payload['acceptance_status']
                elif operation == 'archive':
                    lifecycle = 'archived'
                else:
                    proposal_id = str(UUID(payload['proposal_id']))
                    c.execute('''SELECT proposed_state,after_version FROM "Learner".free_course_credit_revisions
                        WHERE id=%s AND credit_id=%s AND operation='propose' ''', [proposal_id, credit_id])
                    proposal = c.fetchone()
                    if not proposal or proposal[1] != expected_version:
                        raise CreditConflict('Proposal is missing or based on a stale version')
                    c.execute('SELECT 1 FROM "Learner".free_course_credit_revisions WHERE proposal_id=%s', [proposal_id])
                    if c.fetchone():
                        raise CreditConflict('Proposal already resolved')
                    if operation == 'approve_proposal':
                        seconds = _object(proposal[0])['actual_seconds']
                if applied:
                    c.execute('''UPDATE "Learner".free_course_credits SET actual_seconds=%s,duration_state=%s,
                        acceptance_status=%s,lifecycle_status=%s,decided_by=%s,decided_at=%s,decision_reason=%s,
                        version=version+1 WHERE id=%s AND version=%s''',
                        [seconds, 'unknown' if seconds is None else 'known', acceptance, lifecycle,
                         actor_ref, now, reason, credit_id, expected_version])
                    if c.rowcount != 1:
                        raise CreditConflict('Credit version changed')
            c.execute('SELECT to_jsonb(c) FROM "Learner".free_course_credits c WHERE id=%s', [credit_id])
            after = _object(c.fetchone()[0])
            revision_id = str(uuid4())
            c.execute('''INSERT INTO "Learner".free_course_credit_revisions
                (id,credit_id,learner_id,command_key,request_hash,operation,applied,before_version,
                 after_version,actor_ref,reason,before_state,after_state,proposed_state,proposal_id)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s)''',
                [revision_id, credit_id, learner_id, command_key, request_hash, operation, applied,
                 expected_version, after['version'], actor_ref, reason, _json(before) if before else None,
                 _json(after), _json(proposed) if proposed is not None else None, proposal_id])
            return dict(credit=after, revision_id=revision_id, replayed=False)


def read_credits(learner_id, course_ids, *, database='enrolment'):
    """One scoped aggregate, also returning per-activity subtotals.

Only current assignments confer read access. Catalogue archival does not erase
historical awards. NULL duration never becomes verified zero. This projection is
not used by free_course_hours or any existing endpoint until authorized cutover.
"""
    selected = sorted(set(course_ids))
    if not selected:
        return {}
    with connections[database].cursor() as c:
        c.execute('''SELECT a.free_course_ref,c.free_component_ref,c.historical_component_ref,
            count(c.id),count(c.id) FILTER (WHERE c.actual_seconds IS NULL),coalesce(sum(c.actual_seconds),0),policy.award_mode
          FROM "Learner".learner_free_courses a
          LEFT JOIN LATERAL (SELECT p.award_mode FROM curriculum.free_course_credit_policy_versions p
            WHERE p.free_course_ref=a.free_course_ref ORDER BY p.version DESC LIMIT 1) policy ON true
          LEFT JOIN "Learner".free_course_credits c ON c.learner_id=a.learner_id AND c.free_course_ref=a.free_course_ref
            AND c.acceptance_status='accepted' AND c.lifecycle_status='active'
          WHERE a.learner_id=%s AND a.free_course_ref=ANY(%s)
          GROUP BY a.free_course_ref,c.free_component_ref,c.historical_component_ref,policy.award_mode
          ORDER BY a.free_course_ref,c.free_component_ref,c.historical_component_ref''', [learner_id, selected])
        rows = c.fetchall()
    result = {}
    for course, native, historical, count, unknown, seconds, award_mode in rows:
        item = result.setdefault(course, dict(known_accepted_seconds=0, unknown_accepted_credit_count=0,
                                               accepted_credit_count=0, activities=[], award_mode=award_mode))
        item['known_accepted_seconds'] += int(seconds)
        item['unknown_accepted_credit_count'] += unknown
        item['accepted_credit_count'] += count
        if count:
            item['activities'].append(dict(free_component_ref=native, historical_component_ref=historical,
                known_accepted_seconds=int(seconds), unknown_accepted_credit_count=unknown, accepted_credit_count=count))
    for item in result.values():
        unknown, count = item['unknown_accepted_credit_count'], item['accepted_credit_count']
        item['accepted_actual_seconds'] = None if unknown else item['known_accepted_seconds']
        item['duration_state'] = 'unknown' if unknown and unknown == count else 'partial' if unknown else 'complete'
        if not count and item['award_mode'] != 'historical_import':
            item['accepted_actual_seconds'] = None
            item['duration_state'] = 'not_applicable' if item['award_mode'] == 'no_award' else 'unknown'
    return result
