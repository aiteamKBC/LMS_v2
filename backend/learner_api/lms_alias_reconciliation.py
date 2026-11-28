"""Consolidate historical LMS identities into the Learner SSOT.

The scanner is read-only.  Apply mode is intentionally branch guarded and
stores completion-only inventory without awarding OTJ hours or inventing dates,
durations, KSBs, or acceptance decisions.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import re
import uuid


SOURCE_SYSTEM = 'old_lms'
RUN_KIND = 'lms-alias-reconciliation-v1'
PRODUCTION_BRANCH_IDS = {'br-holy-band-abhispwg'}
LOCK_NAMESPACE = 193_650_771


def normalize_email(value):
    return str(value or '').strip().casefold()


def normalize_aptem(value):
    text = str(value or '').strip()
    return text.lstrip('0') or ('0' if text else '')


def normalized_activity_type(value):
    return re.sub(r'[^a-z0-9]+', '', str(value or '').casefold())


def result_is_completed(result):
    status = str(result.get('status') or '').strip().casefold()
    kind = normalized_activity_type(result.get('activity_type'))
    return (
        status in {'accepted', 'complete', 'completed', 'passed'}
        or (kind == 'video' and result.get('video_completed') is True)
        or (kind == 'readingquiz' and result.get('reading_viewed') is True
            and result.get('quiz_passed') is True)
    )


def result_has_completed_quiz(result):
    return (
        normalized_activity_type(result.get('activity_type')) == 'readingquiz'
        and result.get('reading_viewed') is True
        and result.get('quiz_passed') is True
    )


def verify_apply_branch(cursor, expected_branch_id):
    if not expected_branch_id:
        raise ValueError('Apply requires --expected-branch-id for a Neon Child Branch.')
    cursor.execute("SELECT current_setting('neon.branch_id', true)")
    actual = str(cursor.fetchone()[0] or '').strip()
    if not actual:
        raise ValueError('The database did not expose a Neon branch id; apply is blocked.')
    if actual in PRODUCTION_BRANCH_IDS or expected_branch_id in PRODUCTION_BRANCH_IDS:
        raise ValueError('Production is read-only for this reconciliation; use a Neon Child Branch.')
    if actual != expected_branch_id:
        raise ValueError('The connected Neon branch does not match --expected-branch-id.')
    return actual


def _rows(cursor, sql, params=None):
    cursor.execute(sql, params or [])
    names = [column[0] for column in cursor.description]
    return [dict(zip(names, values)) for values in cursor.fetchall()]


def _json(value):
    def default(item):
        if isinstance(item, Decimal):
            return float(item)
        if isinstance(item, datetime):
            return item.isoformat()
        raise TypeError(f'Unsupported JSON value: {type(item).__name__}')
    return json.dumps(value, default=default, sort_keys=True, separators=(',', ':'))


def _candidate_identities(cursor):
    aliases = _rows(cursor, '''SELECT aptem_id,canonical_lms_id,lms_learner_id,
        aptem_email,lms_email,is_primary,first_seen,last_seen,learner_profile_id
        FROM "Last_audit".learner_lms_aliases
        ORDER BY aptem_id,is_primary DESC,lms_learner_id''')
    emails_by_aptem = defaultdict(set)
    aptems_by_email = defaultdict(set)
    aptems_by_source = defaultdict(set)
    for alias in aliases:
        aptem_id = int(alias['aptem_id'])
        for field in ('aptem_email', 'lms_email'):
            email = normalize_email(alias.get(field))
            if email:
                emails_by_aptem[aptem_id].add(email)
                aptems_by_email[email].add(aptem_id)
        aptems_by_source[str(alias['lms_learner_id'])].add(aptem_id)
    candidate_ids = sorted(
        aptem_id for aptem_id, emails in emails_by_aptem.items() if len(emails) > 1
    )
    candidate_set = set(candidate_ids)
    candidate_aliases = [alias for alias in aliases if int(alias['aptem_id']) in candidate_set]
    conflict_ids = {
        aptem_id
        for values in [*aptems_by_email.values(), *aptems_by_source.values()]
        if len(values) > 1
        for aptem_id in values
        if aptem_id in candidate_set
    }
    if not candidate_ids:
        return {
            'candidate_ids': [], 'eligible': {}, 'blocked_ids': set(),
            'aliases': [], 'identity_conflicts': 0,
        }
    profile_ids = sorted({
        int(alias['learner_profile_id']) for alias in candidate_aliases
        if alias.get('learner_profile_id') is not None
    })
    owners = _rows(cursor, '''SELECT l.id AS learner_id,l.enrolment_id,l.programme_id,
        l.aptem_id,l.email AS owner_email,account.id AS account_id,
        account."Email" AS account_email,account.aptem_id AS account_aptem_id
        FROM "Learner".learners l
        LEFT JOIN enrolment."Created_users" account ON account.id=l.enrolment_id
        WHERE l.id=ANY(%s)
        ORDER BY l.id''', [profile_ids]) if profile_ids else []
    owners_by_id = {int(owner['learner_id']): owner for owner in owners}
    aliases_by_aptem = defaultdict(list)
    for alias in candidate_aliases:
        aliases_by_aptem[int(alias['aptem_id'])].append(alias)
    eligible, blocked_ids = {}, set(conflict_ids)
    for aptem_id in candidate_ids:
        source_aliases = aliases_by_aptem.get(aptem_id, [])
        linked_aliases = [alias for alias in source_aliases
                          if alias.get('learner_profile_id') is not None]
        linked_profiles = {int(alias['learner_profile_id']) for alias in linked_aliases}
        canonical_ids = {str(alias['canonical_lms_id']) for alias in source_aliases}
        if len(linked_profiles) != 1 or not source_aliases or len(canonical_ids) != 1:
            blocked_ids.add(aptem_id)
            continue
        owner = owners_by_id.get(next(iter(linked_profiles)))
        if owner is None or owner.get('aptem_id') is None or int(owner['aptem_id']) != aptem_id:
            blocked_ids.add(aptem_id)
            continue
        owner_email = normalize_email(owner.get('owner_email'))
        account_email = normalize_email(owner.get('account_email'))
        account_aptem = normalize_aptem(owner.get('account_aptem_id'))
        account_invalid = owner.get('account_id') is not None and (
            not owner_email or owner_email != account_email
            or (account_aptem and account_aptem != normalize_aptem(aptem_id))
        )
        if (account_invalid
                or any(not normalize_email(alias.get('lms_email')) for alias in linked_aliases)):
            blocked_ids.add(aptem_id)
            continue
        # A NULL profile is historical evidence only. It never inherits current
        # ownership from another alias, an email, APTem ID or old LMS ID.
        eligible[aptem_id] = {'owner': owner, 'aliases': linked_aliases}
    for aptem_id in blocked_ids:
        eligible.pop(aptem_id, None)
    return {
        'candidate_ids': candidate_ids,
        'eligible': eligible,
        'blocked_ids': blocked_ids,
        'aliases': candidate_aliases,
        'identity_conflicts': len(conflict_ids),
    }


def _catalogue(cursor, course_ids):
    if not course_ids:
        return {}, set()
    rows = _rows(cursor, '''SELECT c.id AS source_course_id,c.source_course_ref,
        c.source_course_title,c.curriculum_module_ref,a.id AS source_catalog_activity_id,
        a.source_activity_id,a.source_activity_kind,a.source_activity_title,
        a.source_activity_type,a.curriculum_component_ref,
        material.payload->>'quiz_id' AS material_quiz_id,
        component.type AS component_type,component.status AS component_status,
        component.module_catalogue_id AS component_module_id,
        component.week_id AS component_week_id,
        quiz.id AS linked_quiz_id,quiz.status AS linked_quiz_status,
        quiz.week_id AS linked_quiz_week_id,
        EXISTS (SELECT 1 FROM curriculum.historical_components h
            WHERE h.source_course_id=c.id AND h.source_system=c.source_system
              AND h.source_activity_id=a.source_activity_id
              AND h.historical_only AND h.deleted_at IS NULL) AS historical_only
        FROM curriculum.source_courses c
        JOIN curriculum.source_activities a ON a.source_course_id=c.id
          AND a.source_system=c.source_system AND a.deleted_at IS NULL
        LEFT JOIN curriculum.source_materials material
          ON material.material_id=a.source_material_id
          AND material.source_system=a.source_system AND material.deleted_at IS NULL
        LEFT JOIN curriculum.components component ON component.id=a.curriculum_component_ref
        LEFT JOIN curriculum.quizzes quiz ON quiz.id=CASE
          WHEN component.settings_json->>'linkedQuizId' ~ '^[0-9]+$'
          THEN (component.settings_json->>'linkedQuizId')::bigint END
        WHERE c.source_system=%s AND c.deleted_at IS NULL
          AND c.id=ANY(%s)
        ORDER BY c.id,a.id''', [SOURCE_SYSTEM, course_ids])
    by_key = defaultdict(list)
    course_refs = set()
    for record in rows:
        ref = str(record['source_course_ref'])
        course_refs.add(ref)
        by_key[(int(record['source_course_id']), str(record['source_activity_id']))].append(record)
    return by_key, course_refs


def _direct_quiz_target(catalogue, course_id, activity_id):
    """Resolve exact catalogue evidence only; never infer a quiz from its title."""
    key = f'quiz:{activity_id}'
    definitions = catalogue.get((course_id, key), [])
    if len(definitions) != 1:
        return 'ambiguous', None
    definition = definitions[0]
    if (definition.get('source_course_id') != course_id
            or definition.get('source_activity_id') != key):
        return 'ambiguous', None
    if definition.get('historical_only') is True:
        return 'historical', None
    if (not definition.get('curriculum_component_ref')
            or definition.get('source_activity_kind') != 'quiz'
            or definition.get('component_type') != 'quiz'
            or definition.get('component_status') != 'active'
            or not definition.get('curriculum_module_ref')
            or definition.get('component_module_id') != definition['curriculum_module_ref']
            or not definition.get('linked_quiz_id')
            or not definition.get('component_week_id')
            or definition.get('linked_quiz_week_id') != definition['component_week_id']):
        return 'ambiguous', None
    if definition.get('linked_quiz_status') == 'trash':
        return 'historical', None
    if definition.get('linked_quiz_status') != 'published':
        return 'ambiguous', None
    return 'existing', definition


def _completion_candidates(cursor, eligible):
    aliases_by_source = {}
    source_ids = []
    for aptem_id, bundle in eligible.items():
        for alias in bundle['aliases']:
            source_id = str(alias['lms_learner_id'])
            aliases_by_source[source_id] = (aptem_id, alias)
            source_ids.append(int(source_id))
    if not source_ids:
        return [], {'source_results': 0, 'unmapped_material_results': 0,
                    'unmapped_quiz_results': 0, 'unresolved_activity_ownership': 0,
                    'inactive_membership_results': 0, 'direct_quiz_results_resolved': 0,
                    'historical_mapping_results': 0, 'ambiguous_mapping_results': 0}
    learner_ids = sorted(int(bundle['owner']['learner_id']) for bundle in eligible.values())
    # Legacy IDs are evidence, never canonical learner/course foreign keys.
    # Include alias-scoped unlinked/mismatched rows so the dry run reports them.
    results = _rows(cursor, '''SELECT r.membership_id,r.group_id,r.learner_id,
        r.activity_id,r.activity_type,r.status,r.video_completed,r.reading_viewed,
        r.quiz_passed,r.quiz_score,r.quiz_maximum_score,r.quiz_attempt_number,r.updated_at,
        m.learner_id AS canonical_learner_id,m.source_course_id,
        m.deleted_at AS membership_deleted_at,c.source_system AS course_source_system
        FROM "Learner".source_lms_activity_results r
        LEFT JOIN "Learner".learner_source_course_memberships m ON m.id=r.membership_id
        LEFT JOIN curriculum.source_courses c ON c.id=m.source_course_id
        WHERE m.learner_id=ANY(%s) OR r.learner_id=ANY(%s)
        ORDER BY r.learner_id,r.group_id,r.activity_id''', [learner_ids, source_ids])
    course_ids = sorted({int(record['source_course_id']) for record in results
                         if record.get('source_course_id') is not None})
    catalogue, _ = _catalogue(cursor, course_ids)
    candidates = {}
    unmapped_material = unmapped_quiz = unresolved_ownership = inactive_results = 0
    direct_quiz_results = historical_mapping = ambiguous_mapping = 0

    def add_candidate(result, definition, candidate_kind, source_id):
        aptem_id, _ = aliases_by_source[source_id]
        owner = eligible[aptem_id]['owner']
        source_activity_id = str(definition['source_activity_id'])
        key = (int(owner['learner_id']), int(definition['source_course_id']), source_activity_id)
        candidate = candidates.get(key)
        if candidate is None:
            activity_type = 'quiz' if candidate_kind == 'quiz' else (
                definition.get('source_activity_type') or definition.get('source_activity_kind')
                or result.get('activity_type') or 'learning'
            )
            safe_type = re.sub(r'[^a-z0-9]+', '_', str(activity_type).casefold()).strip('_') or 'learning'
            candidate = {
                **definition,
                'learner_id': int(owner['learner_id']),
                'enrolment_id': owner.get('enrolment_id'),
                'programme_id': owner.get('programme_id'),
                'aptem_id': aptem_id,
                'candidate_kind': candidate_kind,
                'activity_type': safe_type,
                'activity_status': 'passed' if candidate_kind == 'quiz' else 'completed',
                'source_learner_ids': set(),
                'source_updated_at': result.get('updated_at'),
                'quiz_score': result.get('quiz_score') if candidate_kind == 'quiz' else None,
                'quiz_maximum_score': result.get('quiz_maximum_score') if candidate_kind == 'quiz' else None,
                'quiz_attempt_number': result.get('quiz_attempt_number') if candidate_kind == 'quiz' else None,
                'completion_signals': {
                    'status_completed': str(result.get('status') or '').strip().casefold() == 'completed',
                    'video_completed': result.get('video_completed') is True,
                    'reading_viewed': result.get('reading_viewed') is True,
                    'quiz_passed': result.get('quiz_passed') is True,
                },
            }
            candidates[key] = candidate
        candidate['source_learner_ids'].add(source_id)
        if result.get('updated_at') and (
                not candidate.get('source_updated_at')
                or result['updated_at'] > candidate['source_updated_at']):
            candidate['source_updated_at'] = result['updated_at']
        for signal, value in candidate['completion_signals'].items():
            candidate['completion_signals'][signal] = value or (
                signal == 'status_completed' and str(result.get('status') or '').strip().casefold() == 'completed'
                or signal == 'video_completed' and result.get('video_completed') is True
                or signal == 'reading_viewed' and result.get('reading_viewed') is True
                or signal == 'quiz_passed' and result.get('quiz_passed') is True
            )
        if candidate_kind == 'quiz':
            score = result.get('quiz_score')
            maximum = result.get('quiz_maximum_score')
            old_score = candidate.get('quiz_score')
            if score is not None and (old_score is None or Decimal(str(score)) > Decimal(str(old_score))):
                candidate['quiz_score'] = score
                candidate['quiz_maximum_score'] = maximum
            attempt = result.get('quiz_attempt_number')
            if attempt is not None:
                candidate['quiz_attempt_number'] = max(candidate.get('quiz_attempt_number') or 0, attempt)

    for result in results:
        source_id = str(result['learner_id'])
        alias_owner = aliases_by_source.get(source_id)
        if (alias_owner is None or result.get('membership_id') is None
                or result.get('canonical_learner_id') != eligible[alias_owner[0]]['owner']['learner_id']
                or result.get('course_source_system') != SOURCE_SYSTEM):
            unresolved_ownership += 1
            continue
        if result.get('membership_deleted_at') is not None:
            inactive_results += 1
            continue
        if not result_is_completed(result):
            continue
        course_id = int(result['source_course_id'])
        material_id = f"material:{result['activity_id']}"
        material_defs = catalogue.get((course_id, material_id), [])
        if len(material_defs) != 1:
            # A standalone quiz may deliberately have no active material row.
            # Duplicate material definitions remain ambiguous, never bypassed.
            resolution, quiz = _direct_quiz_target(catalogue, course_id, result['activity_id'])
            if (not material_defs and resolution == 'existing'
                    and normalized_activity_type(result.get('activity_type')) == 'readingquiz'
                    and result.get('quiz_passed') is True):
                # Legacy standalone quizzes use Reading+Quiz too, but have no
                # reading component to view. Require the explicit quiz pass;
                # retain the existing combined reading+quiz rule below.
                add_candidate(result, quiz, 'quiz', source_id)
                direct_quiz_results += 1
                continue
            unmapped_material += 1
            if not material_defs and resolution == 'historical':
                historical_mapping += 1
            else:
                ambiguous_mapping += 1
            continue
        material = material_defs[0]
        add_candidate(result, material, 'material', source_id)
        if result_has_completed_quiz(result):
            quiz_id = str(material.get('material_quiz_id') or '').strip()
            quiz_defs = catalogue.get((course_id, f'quiz:{quiz_id}'), []) if quiz_id else []
            if len(quiz_defs) != 1:
                # Only absent legacy metadata may use the exact source activity
                # identity. A conflicting explicit quiz ID is not overridden.
                resolution, quiz = _direct_quiz_target(catalogue, course_id, result['activity_id'])
                if not quiz_id and resolution == 'existing':
                    add_candidate(result, quiz, 'quiz', source_id)
                    direct_quiz_results += 1
                    continue
                unmapped_quiz += 1
                if not quiz_id and resolution == 'historical':
                    historical_mapping += 1
                else:
                    ambiguous_mapping += 1
            else:
                add_candidate(result, quiz_defs[0], 'quiz', source_id)
    output = []
    for candidate in candidates.values():
        candidate['source_learner_ids'] = sorted(candidate['source_learner_ids'])
        candidate['canonical_activity_key'] = (
            f"old_lms:{candidate['learner_id']}:{candidate['source_course_ref']}:"
            f"{candidate['source_activity_id']}"
        )
        output.append(candidate)
    output.sort(key=lambda value: (
        value['learner_id'], str(value['source_course_ref']),
        str(value['source_activity_id']), value['candidate_kind'],
    ))
    return output, {
        'source_results': len(results),
        'unmapped_material_results': unmapped_material,
        'unmapped_quiz_results': unmapped_quiz,
        'unresolved_activity_ownership': unresolved_ownership,
        'inactive_membership_results': inactive_results,
        'direct_quiz_results_resolved': direct_quiz_results,
        'historical_mapping_results': historical_mapping,
        'ambiguous_mapping_results': ambiguous_mapping,
    }


def _course_memberships(cursor, eligible):
    """Read authoritative memberships; aliases cannot create or restore access."""
    owners = {int(bundle['owner']['learner_id']): bundle for bundle in eligible.values()}
    if not owners:
        return [], 0
    rows = _rows(cursor, '''SELECT m.learner_id,m.source_course_id,m.source_learner_id
        FROM "Learner".learner_source_course_memberships m
        JOIN curriculum.source_courses c ON c.id=m.source_course_id
        WHERE m.learner_id=ANY(%s) AND m.deleted_at IS NULL
          AND m.source_relationship='historical'
          AND c.source_system=%s AND c.deleted_at IS NULL
        ORDER BY m.learner_id,m.source_course_id,m.id''', [sorted(owners), SOURCE_SYSTEM])
    memberships, unmapped = {}, 0
    for row in rows:
        bundle = owners[int(row['learner_id'])]
        alias = next((alias for alias in bundle['aliases']
                      if str(alias['lms_learner_id']) == str(row['source_learner_id'])), None)
        if alias is None:
            unmapped += 1
            continue
        key = (int(row['learner_id']), int(row['source_course_id']))
        memberships[key] = {
            **row, 'enrolment_id': bundle['owner'].get('enrolment_id'),
            'is_primary': alias.get('is_primary') is True,
        }
    return list(memberships.values()), unmapped


def _existing_state(cursor, eligible, candidates, memberships):
    learner_ids = sorted(int(bundle['owner']['learner_id']) for bundle in eligible.values())
    alias_by_source = {
        str(alias['lms_learner_id']): {
            'learner_id': int(bundle['owner']['learner_id']),
            'aptem_id': int(alias['aptem_id']),
        }
        for bundle in eligible.values() for alias in bundle['aliases']
    }
    existing_memberships = set()
    if learner_ids:
        existing_memberships = {
            (int(record['learner_id']), int(record['source_course_id']))
            for record in _rows(cursor, '''SELECT learner_id,source_course_id
                FROM "Learner".learner_source_course_memberships
                WHERE learner_id=ANY(%s) AND deleted_at IS NULL''', [learner_ids])
        }
    existing_sources = {}
    if learner_ids:
        existing_sources = {
            (int(record['learner_id']), str(record['source_activity_id'])): record
            for record in _rows(cursor, '''SELECT learner_id,source_activity_id,source_course_ref
                FROM "Learner".learner_activity_sources
                WHERE learner_id=ANY(%s) AND source_system=%s AND deleted_at IS NULL''',
                [learner_ids, SOURCE_SYSTEM])
        }
    progress_rows = _rows(cursor, '''SELECT id,learner_id,source_system,source_activity_id,
        canonical_activity_key,source_payload
        FROM "Learner".learner_progress_entries
        WHERE learner_id=ANY(%s) AND deleted_at IS NULL
        ORDER BY learner_id,id''', [learner_ids]) if learner_ids else []
    direct_progress = defaultdict(set)
    canonical_progress = defaultdict(set)
    journal_progress = defaultdict(set)
    progress_by_id = {}
    for progress in progress_rows:
        learner_id = int(progress['learner_id'])
        progress_id = int(progress['id'])
        progress_by_id[progress_id] = progress
        if progress.get('source_system') == SOURCE_SYSTEM and progress.get('source_activity_id'):
            direct_progress[(learner_id, str(progress['source_activity_id']))].add(progress_id)
        if progress.get('canonical_activity_key'):
            canonical_progress[(learner_id, str(progress['canonical_activity_key']))].add(progress_id)
        payload = progress.get('source_payload')
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (TypeError, ValueError):
                payload = None
        if isinstance(payload, dict) and payload.get('original_source_ref'):
            journal_progress[(learner_id, str(payload['original_source_ref']))].add(progress_id)

    activity_actions = []
    ambiguous_links = 0
    candidate_courses = defaultdict(set)
    for candidate in candidates:
        candidate_courses[(candidate['learner_id'], str(candidate['source_activity_id']))].add(
            candidate['source_course_id'])
    for candidate in candidates:
        source_key = (candidate['learner_id'], str(candidate['source_activity_id']))
        # The downstream source uniqueness key omits course. Do not collapse
        # distinct course memberships into a single activity or create duplicates.
        if len(candidate_courses[source_key]) > 1:
            ambiguous_links += 1
            activity_actions.append({**candidate, 'action': 'ambiguous', 'progress_id': None})
            continue
        if source_key in existing_sources:
            same_course = str(existing_sources[source_key].get('source_course_ref')) == str(candidate['source_course_ref'])
            if not same_course:
                ambiguous_links += 1
            activity_actions.append({**candidate,
                'action': 'existing_source' if same_course else 'ambiguous', 'progress_id': None})
            continue
        routes = [canonical_progress.get(
            (candidate['learner_id'], candidate['canonical_activity_key']), set()
        )]
        if candidate['candidate_kind'] == 'material':
            material_id = str(candidate['source_activity_id']).partition(':')[2]
            routes.append(journal_progress.get((candidate['learner_id'],
                f"la:{candidate['source_course_ref']}:{material_id}"), set()))
        # A bare legacy activity ID cannot establish which course owns progress.
        # Keep unscoped history intact rather than attach it or create a duplicate.
        unscoped_progress = direct_progress.get(source_key, set())
        selected = None
        for route in routes:
            if route:
                selected = route
                break
        if (selected and len(selected) != 1) or (not selected and unscoped_progress):
            ambiguous_links += 1
            activity_actions.append({**candidate, 'action': 'ambiguous', 'progress_id': None})
        elif selected:
            progress_id = next(iter(selected))
            activity_actions.append({**candidate, 'action': 'attach_source',
                                     'progress_id': progress_id,
                                     'progress': progress_by_id[progress_id]})
        else:
            activity_actions.append({**candidate, 'action': 'create_progress', 'progress_id': None})
    return {
        'alias_by_source': alias_by_source,
        'identity_conflicts': 0,
        'missing_memberships': [record for record in memberships
            if (record['learner_id'], record['source_course_id']) not in existing_memberships],
        'activity_actions': activity_actions,
        'ambiguous_activity_links': ambiguous_links,
    }


def inspect(cursor):
    identities = _candidate_identities(cursor)
    candidates, completion = _completion_candidates(cursor, identities['eligible'])
    memberships, unmapped_memberships = _course_memberships(cursor, identities['eligible'])
    existing = _existing_state(cursor, identities['eligible'], candidates, memberships)
    actions = existing['activity_actions']
    summary = {
        'candidate_learners': len(identities['candidate_ids']),
        'eligible_learners': len(identities['eligible']),
        'blocked_learners': len(identities['blocked_ids']),
        'operational_accounts_missing': sum(
            bundle['owner'].get('account_id') is None
            for bundle in identities['eligible'].values()
        ),
        'alias_rows': sum(len(bundle['aliases']) for bundle in identities['eligible'].values()),
        'identity_conflicts': identities['identity_conflicts'] + existing['identity_conflicts'],
        'historical_alias_rows_skipped': sum(
            alias.get('learner_profile_id') is None for alias in identities['aliases']
        ),
        'course_memberships_missing': len(existing['missing_memberships']),
        'course_memberships_unmapped': unmapped_memberships,
        'source_results_scanned': completion['source_results'],
        'completed_activity_candidates': len(candidates),
        'activity_sources_existing': sum(action['action'] == 'existing_source' for action in actions),
        'activity_sources_to_attach': sum(action['action'] == 'attach_source' for action in actions),
        'progress_rows_to_create': sum(action['action'] == 'create_progress' for action in actions),
        'ambiguous_activity_links': existing['ambiguous_activity_links'],
        'unmapped_material_results': completion['unmapped_material_results'],
        'unmapped_quiz_results': completion['unmapped_quiz_results'],
        'unresolved_activity_ownership': completion['unresolved_activity_ownership'],
        'inactive_membership_results': completion['inactive_membership_results'],
        'direct_quiz_results_resolved': completion['direct_quiz_results_resolved'],
        'historical_mapping_results': completion['historical_mapping_results'],
        'ambiguous_mapping_results': completion['ambiguous_mapping_results'],
    }
    return identities, existing, summary


def _identity_payload(alias):
    email = normalize_email(alias.get('lms_email'))
    return {
        'aptem_id': int(alias['aptem_id']),
        'learner_email': email,
        'source_email': email,
        'legacy_alias': True,
        'identity_import': RUN_KIND,
    }


def _source_payload(candidate):
    return {
        'identity_alias_reconciliation': RUN_KIND,
        'identity_lineage': {
            'canonical_learner_id': candidate.get('learner_id'),
            'account_enrolment_id': candidate.get('enrolment_id'),
            'aptem_id': candidate.get('aptem_id'),
        },
        'source_course_ref': str(candidate['source_course_ref']),
        'source_learner_ids': list(candidate['source_learner_ids']),
        'completion_signals': candidate['completion_signals'],
    }


def _insert_activity_source(cursor, candidate, progress_id, canonical_key, run_id):
    payload = _source_payload(candidate)
    fingerprint = hashlib.sha256(
        f"{candidate['learner_id']}|{candidate['source_activity_id']}|{progress_id}".encode()
    ).hexdigest()
    cursor.execute('''INSERT INTO "Learner".learner_activity_sources (
        learner_id,programme_id,source_system,source_activity_id,
        canonical_activity_key,activity_type,title,activity_status,completed,accepted,
        actual_seconds,actual_basis,source_payload,source_updated_at,sync_run_id,
        canonical_progress_id,source_fingerprint,curriculum_component_ref,
        source_course_ref,source_catalog_activity_id
    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,true,false,NULL,%s,%s::jsonb,%s,%s,
        %s,%s,%s,%s,%s)
    ON CONFLICT (learner_id,source_system,source_activity_id) WHERE deleted_at IS NULL
    DO NOTHING RETURNING id''', [
        candidate['learner_id'], candidate.get('programme_id'), SOURCE_SYSTEM,
        candidate['source_activity_id'], canonical_key,
        candidate['activity_type'], candidate.get('source_activity_title') or 'LMS activity',
        candidate['activity_status'], 'lms:completion-only-no-verified-duration',
        _json(payload), candidate.get('source_updated_at'), run_id, progress_id, fingerprint,
        candidate.get('curriculum_component_ref'), str(candidate['source_course_ref']),
        candidate['source_catalog_activity_id'],
    ])
    return cursor.fetchone() is not None


def _insert_progress_entry(cursor, action, entry_order, run_id):
    """Create one canonical progress row while retaining source lineage in JSON."""
    payload = _source_payload(action)
    cursor.execute('''INSERT INTO "Learner".learner_progress_entries (
        id,learner_id,entry_order,kind,module_ref,module_title,component_ref,
        component_title,component_type,quiz_ref,attempt,achieved_score,total_score,
        passed,programme_id,source_system,source_activity_id,
        canonical_activity_key,activity_status,accepted,actual_seconds,actual_basis,
        reporting_month,source_payload,sync_run_id,curriculum_component_ref,
                curriculum_component_fk
    ) VALUES (nextval('"Learner".learner_progress_entries_id_seq'),
        %s,%s,%s,%s,%s,%s,%s,%s,%s,
        %s,%s,%s,%s,%s,%s,%s,%s,%s,
        false,NULL,%s,'',%s::jsonb,%s,%s,
        (SELECT id FROM curriculum.components WHERE id=nullif(%s::text,''))
    ) RETURNING id''', [
        action['learner_id'], entry_order, action['activity_type'],
        action.get('curriculum_module_ref'), action.get('source_course_title') or '',
        action['source_activity_id'], action.get('source_activity_title') or 'LMS activity',
        action['activity_type'],
        action['source_activity_id'].partition(':')[2] if action['candidate_kind'] == 'quiz' else None,
        action.get('quiz_attempt_number'), action.get('quiz_score'),
        action.get('quiz_maximum_score'), True if action['candidate_kind'] == 'quiz' else None,
        action.get('programme_id'), SOURCE_SYSTEM, action['source_activity_id'],
        action['canonical_activity_key'], action['activity_status'],
        'lms:completion-only-no-verified-duration', _json(payload), run_id,
        action.get('curriculum_component_ref'),
        # The key only when the mapped lineage is a current component; an
        # unmatched historical ref keeps its text and a NULL key.
        action.get('curriculum_component_ref'),
    ])
    return int(cursor.fetchone()[0])


def _lock_and_verify_identity_owners(cursor, identities):
    """Lock and re-verify every canonical owner and alias before any apply write."""
    expected = {
        int(bundle['owner']['learner_id']): bundle
        for bundle in identities['eligible'].values()
    }
    learner_ids = sorted(expected)
    if not learner_ids:
        return
    owners = _rows(cursor, '''SELECT id AS learner_id,enrolment_id,programme_id,
        aptem_id,email AS owner_email
        FROM "Learner".learners WHERE id=ANY(%s)
        ORDER BY id FOR KEY SHARE''', [learner_ids])
    if {int(row['learner_id']) for row in owners} != set(learner_ids):
        raise ValueError('Canonical learner ownership changed during apply; transaction rolled back.')
    for row in owners:
        original = expected[int(row['learner_id'])]['owner']
        if (row.get('enrolment_id') != original.get('enrolment_id')
                or row.get('programme_id') != original.get('programme_id')
                or normalize_aptem(row.get('aptem_id')) != normalize_aptem(original.get('aptem_id'))
                or normalize_email(row.get('owner_email')) != normalize_email(original.get('owner_email'))):
            raise ValueError('Canonical learner ownership changed during apply; transaction rolled back.')

    account_ids = sorted({
        int(bundle['owner']['account_id']) for bundle in expected.values()
        if bundle['owner'].get('account_id') is not None
    })
    accounts = _rows(cursor, '''SELECT id,"Email" AS account_email,aptem_id AS account_aptem_id
        FROM enrolment."Created_users" WHERE id=ANY(%s)
        ORDER BY id FOR KEY SHARE''', [account_ids]) if account_ids else []
    accounts_by_id = {int(row['id']): row for row in accounts}
    if set(accounts_by_id) != set(account_ids):
        raise ValueError('Canonical enrolment ownership changed during apply; transaction rolled back.')
    for bundle in expected.values():
        original = bundle['owner']
        if original.get('account_id') is None:
            continue
        account = accounts_by_id[int(original['account_id'])]
        if (normalize_email(account.get('account_email')) != normalize_email(original.get('account_email'))
                or normalize_aptem(account.get('account_aptem_id'))
                != normalize_aptem(original.get('account_aptem_id'))):
            raise ValueError('Canonical enrolment ownership changed during apply; transaction rolled back.')

    aptem_ids = sorted(int(value) for value in identities['eligible'])
    aliases = _rows(cursor, '''SELECT aptem_id,canonical_lms_id,lms_learner_id,
        lms_email,learner_profile_id
        FROM "Last_audit".learner_lms_aliases
        WHERE learner_profile_id=ANY(%s) AND aptem_id=ANY(%s)
        ORDER BY learner_profile_id,aptem_id,lms_learner_id FOR SHARE''',
        [learner_ids, aptem_ids])

    def key(row):
        return (
            int(row['aptem_id']), str(row['canonical_lms_id']), str(row['lms_learner_id']),
            normalize_email(row.get('lms_email')), int(row['learner_profile_id']),
        )

    expected_aliases = {
        key(alias)
        for bundle in identities['eligible'].values()
        for alias in bundle['aliases']
    }
    if {key(alias) for alias in aliases} != expected_aliases:
        raise ValueError('Source alias ownership changed during apply; transaction rolled back.')


def apply(cursor, expected_branch_id):
    branch_id = verify_apply_branch(cursor, expected_branch_id)
    identities, existing, summary = inspect(cursor)
    if summary['identity_conflicts']:
        raise ValueError('Identity conflicts remain; apply is blocked.')
    if summary.get('unresolved_activity_ownership'):
        raise ValueError('Unresolved activity membership ownership remains; apply is blocked.')
    if existing['missing_memberships']:
        raise ValueError('Canonical memberships changed during inspection; apply is blocked.')
    run_key = f"{RUN_KIND}:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}:{uuid.uuid4().hex[:12]}"
    cursor.execute('''INSERT INTO "Learner".activity_sync_runs
        (run_key,run_kind,status,dry_run,source_counts,prompt_version)
        VALUES (%s,%s,'running',false,%s::jsonb,%s) RETURNING id''',
        [run_key, RUN_KIND, _json(summary), RUN_KIND])
    run_id = int(cursor.fetchone()[0])
    for bundle in identities['eligible'].values():
        cursor.execute('SELECT pg_advisory_xact_lock(%s,%s)',
                       [LOCK_NAMESPACE, int(bundle['owner']['learner_id'])])
    _lock_and_verify_identity_owners(cursor, identities)

    # Memberships are supplied by the canonical import. Reconciliation must
    # never reconstruct deleted memberships or grant access from activity history.
    memberships_inserted = 0

    next_orders = {}
    sources_attached = progress_created = source_races = 0
    for action in existing['activity_actions']:
        if action['action'] in {'existing_source', 'ambiguous'}:
            continue
        progress_id = action.get('progress_id')
        canonical_key = action['canonical_activity_key']
        if action['action'] == 'create_progress':
            learner_id = int(action['learner_id'])
            if learner_id not in next_orders:
                cursor.execute('''SELECT coalesce(max(entry_order),0)
                    FROM "Learner".learner_progress_entries
                    WHERE learner_id=%s''', [learner_id])
                next_orders[learner_id] = int(cursor.fetchone()[0])
            next_orders[learner_id] += 1
            # Raw INSERT below: retire this learner's cached KSB progress.
            from .progress_cache import bump_learners
            bump_learners([learner_id])
            progress_id = _insert_progress_entry(
                cursor, action, next_orders[learner_id], run_id,
            )
            progress_created += 1
        elif action.get('progress') and action['progress'].get('canonical_activity_key'):
            canonical_key = str(action['progress']['canonical_activity_key'])
        if _insert_activity_source(cursor, action, progress_id, canonical_key, run_id):
            sources_attached += 1
        else:
            source_races += 1
            if action['action'] == 'create_progress':
                raise ValueError('A source identity changed concurrently during apply.')

    result = {
        **summary,
        'source_aliases_verified': sum(
            len(bundle['aliases']) for bundle in identities['eligible'].values()
        ),
        'course_memberships_inserted': memberships_inserted,
        'activity_sources_attached': sources_attached,
        'progress_rows_created': progress_created,
        'source_conflict_races': source_races,
    }
    cursor.execute('''UPDATE "Learner".activity_sync_runs
        SET status='success',finished_at=now(),result_counts=%s::jsonb,updated_at=now()
        WHERE id=%s''', [_json(result), run_id])
    return {'branch_id': branch_id, 'run_id': run_id, 'run_key': run_key, **result}
