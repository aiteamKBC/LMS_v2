"""Actual revision and HTTP orchestration with synthetic capabilities only."""
from copy import deepcopy
from contextlib import contextmanager
import inspect
import json
from types import SimpleNamespace
from unittest import TestCase, mock

from django.http import JsonResponse
from django.test import RequestFactory
from curriculum_api.catalogue.application.record_revisions import cohort_record_revision
from curriculum_api.catalogue.infrastructure.record_revisions import record_revision
from curriculum_api.catalogue.api.cohort_commands import curriculum_cohort_detail
from curriculum_api.catalogue.domain.holiday_identity import AmbiguousHolidayIdentity


def revision(read):
    return cohort_record_revision(' C ', ensure_module_authoring_tables=lambda: None,
        COHORT_AUTHORING_DETAILS_TABLE='cohorts', record_revision=lambda sources: record_revision(
            sources, authoring_fetch_all=read, STRUCTURE_REVISION_VOLATILE_COLUMNS=('updated_at',), logger=mock.Mock()))


def cohort_caps(row, tx):
    caps = {k: mock.Mock() for k, p in inspect.signature(curriculum_cohort_detail).parameters.items()
            if p.kind == p.KEYWORD_ONLY and p.default == p.empty}
    caps.update(COHORT_AUTHORING_DETAILS_TABLE='cohorts', connection_alias='default',
        JsonResponse=JsonResponse, transaction=tx, resolve_cohort_row=lambda _: deepcopy(row),
        fetch_cohort_row=lambda _: deepcopy(row), clean_str=lambda v: str(v or '').strip(),
        json_body=lambda r: json.loads(r.body), json_error=lambda message, **kw: JsonResponse({'error': message}, **kw),
        format_date=lambda v: str(v or ''), parse_json_value=lambda v, fallback: v or fallback,
        parse_notes_id_list=lambda v: list(v or []), json_db_value=lambda v: v,
        payload_epa_months=lambda p, r: p.get('epaMonths', r.get('epa_months')),
        payload_apprenticeship_end_override=lambda p, r: r.get('apprenticeship_end_override'),
        apprenticeship_end_override_sent=lambda p: 'apprenticeshipEndOverride' in p,
        cohort_apprenticeship_end_date=lambda end, months, override: override or end,
        title_case_status=lambda archived, start, end: 'archived' if archived else 'active',
        curriculum_name_only_patch=lambda p: set(p) <= {'name', 'expectedRevision'} and 'name' in p,
        cohort_rename_bindings=lambda: (type('RenameConflict', (Exception,), {}), lambda *a: None),
        requested_expected_revision=lambda request, p: p.get('expectedRevision', ''),
        record_conflict_response=lambda expected, actual, **kw: JsonResponse({'conflict': True}, status=409),
        cohort_record_revision=lambda _: 'revision', cohort_conflict_record=lambda _: row)
    return caps


class SelectionRevisionTests(TestCase):
    def test_canonical_decisions_order_and_replacement_ids(self):
        rows = {'cohorts': [{'cohort_id': 'C', 'name': 'Keep'}], 'cohort_calendar_holidays': [
            {'id': 1, 'calendar_holiday_id': 'local:1', 'decision': 'include'},
            {'id': 2, 'calendar_holiday_id': 'country:1', 'decision': 'exclude'}]}
        calls = []
        def read(table, where, params, **kw):
            calls.append((table, where, params, kw))
            return deepcopy(rows[table])
        first = revision(read)
        self.assertEqual(len(first), 32)
        self.assertEqual(calls[1][:3], ('cohort_calendar_holidays', 'cohort_id = %s', ['C']))
        rows['cohort_calendar_holidays'].reverse()
        rows['cohort_calendar_holidays'][0]['id'] = 900
        self.assertEqual(revision(read), first)
        rows['cohort_calendar_holidays'][0]['decision'] = 'include'
        self.assertNotEqual(revision(read), first)
        rows['cohort_calendar_holidays'][0]['calendar_holiday_id'] = 'local:2'
        self.assertNotEqual(revision(read), first)

    def test_unreadable_relationships_fail_closed(self):
        self.assertEqual(revision(lambda table, *a, **k: [{'cohort_id': 'C'}] if table == 'cohorts' else [{}]), '')

    def test_existing_five_field_sources_keep_their_digest(self):
        from curriculum_api.catalogue.domain.structure_revision import revision_digest
        rows = [{'id': 'B'}, {'id': 'A'}]
        result = record_revision([('row', 'table', '', [], 'id')], authoring_fetch_all=lambda *a, **k: rows,
                                 STRUCTURE_REVISION_VOLATILE_COLUMNS=(), logger=mock.Mock())
        self.assertEqual(result, revision_digest([['row', [{'id': 'A'}, {'id': 'B'}]]]))

    def test_patch_locks_then_rereads_and_compares_before_write(self):
        events = []
        @contextmanager
        def atomic(**kw):
            self.assertEqual(kw, {'using': 'default'})
            events.append('begin')
            yield
            events.append('commit')
        tx = SimpleNamespace(atomic=atomic, on_commit=lambda callback, **kw: callback())
        row = {'cohort_id': 'C', 'end_date': '2026-12-31', 'status': 'active'}
        caps = cohort_caps(row, tx)
        caps.update(lock_record_row=lambda *a: events.append('lock'),
            fetch_cohort_row=lambda _: (events.append('read'), row)[1],
            cohort_record_revision=lambda _: (events.append('revision'), 'current')[1],
            update_cohort_fields=lambda *a, **kw: events.append('write'),
            invalidate_curriculum_cache=lambda: events.append('invalidate'))
        response = curriculum_cohort_detail(RequestFactory().patch('/', json.dumps({'expectedRevision': 'old', 'holidayIds': []}),
            content_type='application/json'), 'C', **caps)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(events, ['begin', 'lock', 'read', 'revision', 'commit'])

    def test_ambiguous_patch_rolls_back_before_409(self):
        events = []
        @contextmanager
        def atomic(**kw):
            try:
                yield
            except AmbiguousHolidayIdentity:
                events.append('rollback')
                raise
        caps = cohort_caps({'cohort_id': 'C'}, SimpleNamespace(atomic=atomic))
        caps['update_cohort_fields'].side_effect = AmbiguousHolidayIdentity('Ambiguous holiday')
        response = curriculum_cohort_detail(RequestFactory().patch('/', json.dumps({'holidayIds': ['shared']}),
            content_type='application/json'), 'C', **caps)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(events, ['rollback'])
        caps['invalidate_curriculum_cache'].assert_not_called()
