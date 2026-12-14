"""Read-only Overall OTJ from persisted canonical progress and its lineage."""
from collections import Counter, defaultdict
from decimal import Decimal

import psycopg
from django.db import DatabaseError
from django.http import JsonResponse
from django.views.decorators.http import require_GET
from login.permissions import learner_self_or_staff
from old_otjh.service import ServiceError

from . import canonical_learning as canonical, journal_sources
from .canonical_hours import stored_overall_allocation
from .credit_identity import LedgerOwnershipError, ledger_identity_keys


def _hours(seconds):
    return float(round(seconds / Decimal(3600), 4))


def project_overall(owner_id, records, *, unrepresented_sources=0, unrepresented_completions=0):
    """Count persisted awards once; unresolved facts cannot claim completeness.

    Collision groups are withheld in full, not resolved with a new retake or
    approval policy. Known ledger seconds with missing/conflicting allocations
    stay in the lifetime subtotal but are explicitly unattributed by month.
    No raw identifiers, source payloads or historical evidence are returned.
    """
    if type(owner_id) is not int or owner_id <= 0:
        raise ValueError('Canonical owner required')
    if any(type(value) is not int or value < 0 for value in (unrepresented_sources, unrepresented_completions)):
        raise ValueError('Invalid coverage count')
    unique, conflicts = {}, set()
    for record in records:
        if record.get('learner_id') != owner_id:
            raise ValueError('Ledger owner mismatch')
        if record.get('deleted_at') is not None:
            continue
        ident = record.get('id')
        if type(ident) is not int or ident <= 0:
            raise ValueError('Persisted progress identity required')
        if ident in unique and unique[ident] != record:
            conflicts.add(ident)
        unique.setdefault(ident, record)
    eligible = {ident: record for ident, record in unique.items() if record.get('accepted') is True}
    aliases, malformed = {}, set()
    for ident, record in eligible.items():
        try:
            keys = ledger_identity_keys(owner_id, record)
        except LedgerOwnershipError:
            raise
        except (ValueError, TypeError, KeyError):
            malformed.add(ident)
            continue
        for key in keys:
            previous = aliases.setdefault(key, ident)
            if previous != ident:
                conflicts.update((previous, ident))
    totals = {'programme': Decimal(0), 'free': Decimal(0)}
    unattributed = dict(totals)
    months = defaultdict(lambda: {'programme': Decimal(0), 'free': Decimal(0)})
    reasons = Counter()
    reasons['ambiguous_identity'] = len(conflicts - eligible.keys())
    for ident, record in eligible.items():
        if ident in conflicts:
            reasons['ambiguous_identity'] += 1
            continue
        if ident in malformed:
            reasons['invalid_source_identity'] += 1
            continue
        if bool(record.get('free_course_ref')) != bool(record.get('free_component_ref')):
            reasons['ambiguous_course_identity'] += 1
            continue
        scope = 'free' if canonical.is_free_course_record(record) else 'programme'
        seconds, parts, issue = stored_overall_allocation(record)
        if issue:
            reasons[issue] += 1
        if seconds is None:
            continue
        totals[scope] += seconds
        if issue:
            unattributed[scope] += seconds
        else:
            for month, amount in parts:
                months[month][scope] += amount
    if unrepresented_sources:
        reasons['accepted_source_without_ledger'] = unrepresented_sources
    if unrepresented_completions:
        reasons['free_course_completion_without_ledger'] = unrepresented_completions
    known = totals['programme'] + totals['free']
    unresolved = sum(reasons.values())
    return {
        'status': 'partial' if unresolved else 'ready',
        'actual_hours': None if unresolved else _hours(known),
        'known_actual_hours': _hours(known),
        'known_actual_seconds': str(known),
        'programme_actual_hours': _hours(totals['programme']),
        # Retained response name for the existing Overall client.
        'historical_free_course_hours': _hours(totals['free']),
        'unattributed_free_course_seconds': str(unattributed['free']),
        'unattributed_programme_seconds': str(unattributed['programme']),
        'unresolved_credit_count': unresolved,
        # No course-policy registry is consulted: do not invent reviewed scope.
        'unreviewed_course_count': None,
        'unresolved_record_count': unresolved,
        'coverage': 'existing_canonical_ledger',
        'issues': [{'code': code, 'count': count} for code, count in sorted(reasons.items()) if count],
        'months': [
            {'month': month, 'known_actual_seconds': str(values['programme'] + values['free']),
             'known_actual_hours': _hours(values['programme'] + values['free']),
             'programme_actual_hours': _hours(values['programme']),
             'historical_free_course_hours': _hours(values['free'])}
            for month, values in sorted(months.items())],
    }


def read_overall(owner, *, records=None, database='enrolment'):
    """Owner authorization precedes this read; no schema probes or credit store."""
    coverage = {}
    if records is None:
        records, coverage = canonical.overall_facts_for(owner, database=database)
    return project_overall(owner['id'], records, **coverage)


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
