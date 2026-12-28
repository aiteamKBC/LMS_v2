"""Exercise the home card with synthetic assignments, without Django or database access."""
import ast
import html
import re
import unittest
from copy import deepcopy
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo


def home_card(modules, assigned, *, now=None, programme='Business', kind='commercial'):
    source = SimpleNamespace(programme=programme, cohort='Autumn', group='A',
                             _dashboard_assigned_ids=set(assigned))
    namespace = dict(
        UK=ZoneInfo('Europe/London'), html=html, re=re, connections={'enrolment': MagicMock()},
        header_identity=lambda *a, **kw: {'programmeStatus': 'Active'},
        header_profile=lambda *a: (None, None),
        dashboard_modules=lambda *a: ([m['id'] for m in modules], modules),
        current_coach=lambda *a: {'coach_name': 'Coach', 'coach_email': ''},
        header_sessions=lambda *a: [], lecture_href=lambda *a: None,
        plan_reviews=lambda *a, **kw: [], next_review=lambda *a: None,
        upcoming_assignment_deadlines=lambda *a, **kw: [],
    )
    # Load the actual projection without starting application services or reading settings.
    for filename, names in (
        ('subject_content.py', {'clean_text'}),
        ('learner_detail.py', {'_iso_date'}),
        ('dashboard_header.py', {'build_minimal_header', 'header_modules',
                                 'selected_header_modules', 'weekly_header_candidates'}),
    ):
        tree = ast.parse(Path(__file__).with_name(filename).read_text(encoding='utf-8'))
        tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        exec(compile(tree, filename, 'exec'), namespace)
    return namespace['build_minimal_header'](
        source, kind, 42, now=now or datetime(2026, 12, 16, 12, tzinfo=timezone.utc))


def module(key, **fields):
    return dict({'id': key, 'title': key, 'programme_name': 'Business', 'cohort_name': 'Autumn',
                 'group_name': 'A', 'start_date': None, 'end_date': None, 'week_count': 2,
                 'can_be_current': True}, **fields)


class DashboardModuleCardTests(unittest.TestCase):
    def setUp(self):
        self.old = module('Undated')
        self.live = module('Teaching', group_name='B', programme_name=' BUSINESS ',
                           start_date=date(2026, 10, 2), end_date=date(2027, 1, 22))

    def test_undated_placement_does_not_hide_active_assignment_or_change_the_plan(self):
        modules = [self.old, self.live]
        original = deepcopy(modules)
        result = home_card(modules, ['Undated', 'Teaching'])
        self.assertEqual(result['moduleLabel'], 'Current module')
        self.assertEqual(result['modules'], [{'id': 'Teaching', 'title': 'Teaching'}])
        self.assertEqual(result['initialWeeklyModuleId'], 'Teaching')
        self.assertEqual(modules, original)

    def test_upcoming_placement_is_available_for_weekly_plan(self):
        upcoming = module('Next', start_date=date(2027, 1, 1), end_date=date(2027, 2, 1))
        result = home_card([upcoming, self.live], ['Next', 'Teaching'])
        self.assertEqual((result['moduleLabel'], result['modules']), ('Module', []))
        self.assertEqual(result['initialWeeklyModuleId'], 'Next')

    def test_home_card_is_empty_when_only_upcoming_past_or_undated_modules_exist(self):
        upcoming = module('Next', start_date=date(2027, 1, 1), end_date=date(2027, 2, 1))
        past = module('Last', start_date=date(2026, 9, 1), end_date=date(2026, 10, 1))
        for kind in ('commercial', 'apprenticeship'):
            for candidate in (upcoming, past, self.old):
                with self.subTest(kind=kind, candidate=candidate['id']):
                    result = home_card([candidate], [candidate['id']], kind=kind)
                    self.assertEqual((result['moduleLabel'], result['modules']), ('Module', []))

    def test_never_promotes_history_other_programmes_archived_or_unassigned_modules(self):
        for extra, assigned in [
            ({}, ['Undated']), ({'programme_name': 'Law'}, ['Undated', 'Teaching']),
            ({'can_be_current': False}, ['Undated', 'Teaching']),
            ({'end_date': date(2026, 12, 15)}, ['Undated', 'Teaching']),
            ({'start_date': date(2026, 12, 17)}, ['Undated', 'Teaching']),
        ]:
            with self.subTest(extra=extra, assigned=assigned):
                result = home_card([self.old, {**self.live, **extra}], assigned)
                self.assertEqual((result['moduleLabel'], result['modules']), ('Module', []))

    def test_same_day_overlap_respects_the_uk_date_and_uses_the_existing_order(self):
        active = {**self.live, 'start_date': date(2026, 7, 2), 'end_date': date(2026, 7, 2)}
        second = {**active, 'id': 'Another', 'title': 'Another'}
        result = home_card([self.old, active, second], ['Undated', 'Teaching', 'Another'],
                           now=datetime(2026, 7, 1, 23, 30, tzinfo=timezone.utc))
        self.assertEqual(result['moduleLabel'], 'Current modules')
        self.assertEqual([m['id'] for m in result['modules']], ['Another', 'Teaching'])
