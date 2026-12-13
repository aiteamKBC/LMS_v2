"""Combined accepted OTJ, preserving the separate programme and Free Course authorities."""
import json
import re
from collections import defaultdict
from decimal import Decimal

import psycopg
from django.db import DatabaseError, connections
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff

from . import canonical_learning as canonical, journal_sources
from .free_course_credits import CreditConflict, reporting_allocations
from .credit_identity import IDENTITY_NAMESPACE, IDENTITY_RELATION, source_identity_keys
from old_otjh.service import ServiceError


def _hours(seconds):
    return float(round(seconds / Decimal(3600), 4))


def project_overall(owner_id, records, credits, *, uncovered_courses=0, held_credits=0):
    """Count the two authorities once; never add Free Course Progress or authored hours."""
    programme = defaultdict(Decimal)
    free = defaultdict(Decimal)
    programme_ids = set()
    programme_source_keys = set()
    unknown = 0
    programme_unattributed = Decimal(0)
    for record in canonical.main_programme_records(records):
        if record.get('learner_id') not in (None, owner_id):
            raise CreditConflict('Programme owner mismatch')
        if not canonical.counts_as_actual(record):
            continue
        programme_ids.add(record['id'])
        programme_source_keys.update(source_identity_keys(owner_id, record))
        for part in canonical.allocations(record):
            value = part.get('actual_seconds')
            if value is None:
                unknown += 1
                continue
            seconds = Decimal(str(value))
            if not seconds.is_finite() or seconds < 0:
                raise CreditConflict('Invalid programme duration')
            month = str(part.get('reporting_month') or '')
            if not re.fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', month) or month.startswith('0000'):
                if seconds:
                    programme_unattributed += seconds
                    unknown += 1
                continue
            programme[month] += seconds
    seen = set()
    seen_source_keys = set()
    unattributed = Decimal(0)
    for credit in credits:
        if credit['learner_id'] != owner_id or credit['id'] in seen:
            raise CreditConflict('Credit ownership or identity conflict')
        seen.add(credit['id'])
        if credit['acceptance_status'] != 'accepted' or credit['lifecycle_status'] != 'active':
            continue
        if credit['award_mode'] != 'historical_import' or credit['policy_scope'] != 'historical':
            raise CreditConflict('Historical award policy required')
        if programme_ids.intersection(credit.get('progress_ids') or []):
            raise CreditConflict('Historical credit overlaps programme credit')
        source_keys = set(credit.get('source_keys') or [])
        if programme_source_keys.intersection(source_keys) or seen_source_keys.intersection(source_keys):
            raise CreditConflict('Historical credit source overlaps an existing award')
        seen_source_keys.update(source_keys)
        seconds = credit['actual_seconds']
        if seconds is None:
            unknown += 1
            continue
        parts = credit['reporting_allocations']
        if parts is None:
            unknown += 1
            unattributed += Decimal(seconds)
            continue
        parts = json.loads(parts) if isinstance(parts, str) else parts
        for part in reporting_allocations(parts, seconds):
            free[part['month']] += Decimal(part['seconds'])
    programme_seconds = sum(programme.values(), Decimal(0)) + programme_unattributed
    free_seconds = sum(free.values(), Decimal(0)) + unattributed
    known = programme_seconds + free_seconds
    complete = not (unknown or uncovered_courses or held_credits)
    return {
        'status': 'ready' if complete else 'partial',
        'actual_hours': _hours(known) if complete else None,
        'known_actual_hours': _hours(known),
        'known_actual_seconds': str(known),
        'programme_actual_hours': _hours(programme_seconds),
        'historical_free_course_hours': _hours(free_seconds),
        'unattributed_free_course_seconds': str(unattributed),
        'unattributed_programme_seconds': str(programme_unattributed),
        'unresolved_credit_count': unknown + held_credits,
        'unreviewed_course_count': uncovered_courses,
        'months': [
            {'month': month, 'known_actual_seconds': str(programme[month] + free[month]),
             'known_actual_hours': _hours(programme[month] + free[month]),
             'programme_actual_hours': _hours(programme[month]),
             'historical_free_course_hours': _hours(free[month])}
            for month in sorted(set(programme) | set(free))
        ],
    }


def read_overall(owner, *, records=None, database='enrolment'):
    """The caller supplies a server-verified canonical owner; reads are bounded by owner."""
    owner_id = owner['id']
    with connections[database].cursor() as cursor:
        cursor.execute('''SELECT EXISTS (SELECT 1 FROM information_schema.columns
            WHERE table_schema='Learner' AND table_name='free_course_credits'
              AND column_name='reporting_allocations')''')
        if not cursor.fetchone()[0]:
            return {'status': 'unavailable', 'actual_hours': None, 'months': []}
        cursor.execute('''SELECT c.id,c.learner_id,c.actual_seconds,c.reporting_allocations,
            c.acceptance_status,c.lifecycle_status,p.award_mode,p.scope,
            coalesce(array_agg(DISTINCT s.progress_id) FILTER (WHERE s.progress_id IS NOT NULL),ARRAY[]::bigint[]),
            coalesce(array_agg(DISTINCT s.source_key) FILTER (WHERE s.namespace=%s AND s.source_relation=%s),ARRAY[]::text[])
            FROM "Learner".free_course_credits c
            JOIN curriculum.free_course_credit_policy_versions p ON p.id=c.policy_version_id
            LEFT JOIN "Learner".free_course_credit_sources s ON s.credit_id=c.id AND s.learner_id=c.learner_id
            WHERE c.learner_id=%s AND c.acceptance_status='accepted' AND c.lifecycle_status='active'
            GROUP BY c.id,p.award_mode,p.scope ORDER BY c.id''', [IDENTITY_NAMESPACE, IDENTITY_RELATION, owner_id])
        columns = ('id', 'learner_id', 'actual_seconds', 'reporting_allocations', 'acceptance_status',
                   'lifecycle_status', 'award_mode', 'policy_scope', 'progress_ids', 'source_keys')
        credits = [dict(zip(columns, row)) for row in cursor.fetchall()]
        cursor.execute('''WITH latest AS (
            SELECT DISTINCT ON (free_course_ref) id,free_course_ref,effective_scope
            FROM curriculum.free_course_credit_policy_versions ORDER BY free_course_ref,version DESC
            ), scopes AS (
            SELECT free_course_ref FROM "Learner".learner_free_courses WHERE learner_id=%s
            UNION SELECT free_course_ref FROM "Learner".free_course_credits WHERE learner_id=%s
            UNION SELECT free_course_ref FROM latest WHERE effective_scope->'held_counts_by_learner' ? %s
            ) SELECT policy.id,policy.effective_scope->'held_counts_by_learner'->>%s,
              coalesce(policy.effective_scope->'reviewed_owner_ids' ? %s,false)
            FROM scopes LEFT JOIN latest policy USING (free_course_ref)''',
            [owner_id, owner_id, str(owner_id), str(owner_id), str(owner_id)])
        policies = cursor.fetchall()
    uncovered = sum(policy_id is None or not reviewed for policy_id, _, reviewed in policies)
    held_counts = [int(count or 0) for _, count, _ in policies]
    if any(count < 0 for count in held_counts):
        raise CreditConflict('Invalid historical coverage')
    held = sum(held_counts)
    # Overall learner credit has one perspective for the owner and authorized
    # staff; retained coach report conventions do not change this new total.
    with journal_sources.learner_journal_reads():
        records = canonical.entries_for(owner, lineage_only=True, monthly_summary=True) if records is None else records
        return project_overall(owner_id, records, credits, uncovered_courses=uncovered, held_credits=held)


@require_GET
@learner_self_or_staff(kwarg='pk')
@journal_sources.learner_journal_view
def learner_overall_otjh(request, kind, pk):
    from .learner_detail import SOURCE_MODELS
    model = SOURCE_MODELS.get(kind)
    if model is None:
        return JsonResponse({'error': 'Unknown learner kind.'}, status=404)
    try:
        source = model.all_learners.only('id').get(pk=pk)
        payload = read_overall(canonical.require_profile(source.pk))
    except model.DoesNotExist:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    except ServiceError as error:
        return JsonResponse({'error': str(error)}, status=error.status)
    except ValueError:
        return JsonResponse({'error': 'Historical hours require review.'}, status=409)
    except (DatabaseError, psycopg.Error):
        return JsonResponse({'error': 'Could not load overall OTJ hours. Please try again.'}, status=503)
    response = JsonResponse(payload)
    response['Cache-Control'] = 'private, no-store'
    return response
