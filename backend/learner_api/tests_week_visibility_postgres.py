"""The shared deleted-row rule against real rows (PostgreSQL only).

Kept apart from ``test_week_visibility_no_db`` so that module stays database-free:
any suite that asks for a database cannot build one on sqlite.

The fixture mirrors the AI in Marketing incident: a running module still holds
a set of weeks and components from an earlier archive, stamped with its own id,
sharing week numbers with the live set and sorting first by id.
"""
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.conf import settings
from django.db import connections
from django.test import RequestFactory, TestCase

from curriculum_api.week_visibility import visible_child_sql, visible_week_sql

ENROLMENT_IS_POSTGRES = settings.DATABASES.get('enrolment', {}).get('ENGINE', '').endswith('postgresql')

class IncidentFixture:
    """Rows shaped like the incident, written through ``ALIAS``.

    Readers use different aliases -- separate connections, each inside its
    own uncommitted test transaction -- so the rows go through the one the
    readers under test read from.
    """

    databases = {'default', 'enrolment'}
    ALIAS = 'enrolment'
    LIVE_MOD = 'MOD-WV-LIVE'
    ARCHIVED_MOD = 'MOD-WV-ARCHIVED'
    PROGRAMME_MOD = 'MOD-WV-PROGRAMME'

    def _module(self, cur, module_id, status='active'):
        cur.execute('''INSERT INTO curriculum.modules (module_catalogue_id, title, status)
            VALUES (%s, %s, %s)''', [module_id, module_id, status])

    def _week(self, cur, week_id, module_id, number, title, status='active'):
        cur.execute('''INSERT INTO curriculum.weeks
            (id, module_catalogue_id, week_number, display_order, title, status)
            VALUES (%s, %s, %s, %s, %s, %s)''',
                    [week_id, module_id, number, number - 1, title, status])

    def _component(self, cur, component_id, module_id, week_id, title, status='active', otjh=1):
        cur.execute('''INSERT INTO curriculum.components
            (id, module_catalogue_id, week_id, type, title, display_order, expected_otjh,
             status)
            VALUES (%s, %s, %s, 'reading', %s, 0, %s, %s)''',
                    [component_id, module_id, week_id, title, otjh, status])

    def _mapping(self, cur, mapping_id, module_id, week_id, component_id, code, status='active'):
        cur.execute('''INSERT INTO curriculum.ksb_component_mappings
            (id, component_id, status)
            VALUES (%s, %s, %s)''', [mapping_id, component_id, status])

    def _visible(self, module_id):
        with connections['enrolment'].cursor() as cur:
            cur.execute('SELECT DISTINCT ON (w.week_number) w.week_number, w.title FROM curriculum.weeks w '
                        f'WHERE w.module_catalogue_id=%s AND {visible_week_sql("w")} '
                        'ORDER BY w.week_number, w.display_order, w.id', [module_id])
            return cur.fetchall()

    def _visible_ids(self, table, module_id):
        with connections['enrolment'].cursor() as cur:
            if table == 'ksb_mappings':
                cur.execute(f'''SELECT t.id FROM curriculum.ksb_component_mappings t
                    JOIN curriculum.components c ON c.id=t.component_id
                    WHERE c.module_catalogue_id=%s AND {visible_child_sql("t")} ORDER BY t.id''',
                            [module_id])
            else:
                cur.execute(f'SELECT t.id FROM curriculum.{table} t '
                            f'WHERE t.module_catalogue_id=%s AND {visible_child_sql("t")} ORDER BY t.id',
                            [module_id])
            return [str(row[0]) for row in cur.fetchall()]

    def setUp(self):
        with connections[self.ALIAS].cursor() as cur:
            cur.execute('''CREATE TABLE IF NOT EXISTS curriculum.quiz_component_links
                (id bigserial PRIMARY KEY, component_id text, quiz_id bigint)''')
            # Running module: a stale set from an earlier archive shares week
            # numbers with the live set and sorts first by id.
            self._module(cur, self.LIVE_MOD)
            self._week(cur, 'WEEK-A-GHOST-1', self.LIVE_MOD, 1, 'Event MasterClass', 'inactive')
            self._week(cur, 'WEEK-A-GHOST-2', self.LIVE_MOD, 2, 'Introduction', 'inactive')
            self._week(cur, 'WEEK-B-LIVE-1', self.LIVE_MOD, 1, 'Introduction')
            self._week(cur, 'WEEK-B-LIVE-2', self.LIVE_MOD, 2, 'Data')
            self._week(cur, 'WEEK-B-REMOVED-3', self.LIVE_MOD, 3, 'Removed by author', 'inactive')
            self._component(cur, 'COMP-A-GHOST-1', self.LIVE_MOD, 'WEEK-A-GHOST-1', 'Ghost reading', 'inactive', 123)
            self._component(cur, 'COMP-B-LIVE-1', self.LIVE_MOD, 'WEEK-B-LIVE-1', 'Live reading')
            # A ghost component left on a LIVE week: hidden by its own stamp,
            # not by its week.
            self._component(cur, 'COMP-B-GHOST-ON-LIVE', self.LIVE_MOD, 'WEEK-B-LIVE-1', 'Ghost on live week', 'inactive', 50)
            self._component(cur, 'COMP-B-REMOVED', self.LIVE_MOD, 'WEEK-B-LIVE-2', 'Removed by author', 'inactive')
            self._mapping(cur, 'MAP-B-LIVE', self.LIVE_MOD, 'WEEK-B-LIVE-1', 'COMP-B-LIVE-1', 'K1')
            self._mapping(cur, 'MAP-B-GHOST', self.LIVE_MOD, 'WEEK-B-LIVE-1', 'COMP-B-LIVE-1', 'K9', 'inactive')
            # Module archived on its own: rows stamped by that same archive stay
            # history; an older ghost and a row the author removed do not.
            self._module(cur, self.ARCHIVED_MOD, 'inactive')
            self._week(cur, 'WEEK-C-GHOST-1', self.ARCHIVED_MOD, 1, 'Stale', 'inactive')
            self._week(cur, 'WEEK-D-HIST-1', self.ARCHIVED_MOD, 1, 'History 1')
            self._week(cur, 'WEEK-D-HIST-2', self.ARCHIVED_MOD, 2, 'History 2')
            self._week(cur, 'WEEK-D-REMOVED-3', self.ARCHIVED_MOD, 3, 'Removed first', 'inactive')
            self._week(cur, 'WEEK-D-OTHER-4', self.ARCHIVED_MOD, 4, 'Other parent', 'inactive')
            self._component(cur, 'COMP-C-GHOST', self.ARCHIVED_MOD, 'WEEK-C-GHOST-1', 'Stale', 'inactive')
            self._component(cur, 'COMP-D-HIST', self.ARCHIVED_MOD, 'WEEK-D-HIST-1', 'History')
            # Archived with its programme: module and rows share the programme stamp.
            self._module(cur, self.PROGRAMME_MOD, 'inactive')
            self._week(cur, 'WEEK-E-HIST-1', self.PROGRAMME_MOD, 1, 'Programme history')
            self._component(cur, 'COMP-E-HIST', self.PROGRAMME_MOD, 'WEEK-E-HIST-1', 'Programme history')


@skipUnless(ENROLMENT_IS_POSTGRES, 'needs PostgreSQL (interval arithmetic, curriculum schema)')
class VisibleWeekPostgresTests(IncidentFixture, TestCase):
    """The rule, and the readers on the `enrolment` alias, against real rows."""

    # ---------------------------------------------------------------- the rule

    def test_running_module_shows_only_live_weeks_despite_duplicate_numbers(self):
        self.assertEqual(self._visible(self.LIVE_MOD), [(1, 'Introduction'), (2, 'Data')])

    def test_archived_module_keeps_the_weeks_archived_with_it(self):
        self.assertEqual(self._visible(self.ARCHIVED_MOD), [(1, 'History 1'), (2, 'History 2')])

    def test_programme_archive_keeps_its_weeks(self):
        self.assertEqual(self._visible(self.PROGRAMME_MOD), [(1, 'Programme history')])

    def test_running_module_shows_only_live_components_and_mappings(self):
        self.assertEqual(self._visible_ids('components', self.LIVE_MOD), ['COMP-B-LIVE-1'])
        self.assertEqual(self._visible_ids('ksb_mappings', self.LIVE_MOD), ['MAP-B-LIVE'])

    def test_archived_modules_keep_only_the_components_archived_with_them(self):
        self.assertEqual(self._visible_ids('components', self.ARCHIVED_MOD), ['COMP-D-HIST'])
        self.assertEqual(self._visible_ids('components', self.PROGRAMME_MOD), ['COMP-E-HIST'])

    # -------------------------------------------------------- the reader paths

    def test_training_plan_builder_pickers_list_only_live_rows(self):
        from learner_api import curriculum

        factory = RequestFactory()
        weeks = curriculum.weeks(factory.get('/', {'module': self.LIVE_MOD}))
        self.assertEqual(weeks.status_code, 200, weeks.content)
        self.assertEqual([row['id'] for row in json.loads(weeks.content)['results']],
                         ['WEEK-B-LIVE-1', 'WEEK-B-LIVE-2'])
        components = curriculum.components(factory.get('/', {'week': 'WEEK-B-LIVE-1'}))
        self.assertEqual([row['id'] for row in json.loads(components.content)['results']],
                         ['COMP-B-LIVE-1'])

    def test_dashboard_components_exclude_ghost_hours(self):
        from learner_api.dashboard_metrics import load_native_components_bulk

        rows = load_native_components_bulk([self.LIVE_MOD])[self.LIVE_MOD]
        self.assertEqual([str(row['id']) for row in rows], ['COMP-B-LIVE-1'])

    def test_legacy_week_titles_resolve_to_the_live_week(self):
        from learner_api.learner_detail import _resolve_week_ids

        resolved = _resolve_week_ids([{'module': self.LIVE_MOD, 'week': 'Introduction'}])
        self.assertEqual(resolved, {(self.LIVE_MOD, 'Introduction'): 'WEEK-B-LIVE-1'})

    def _teaching_lectures(self):
        with connections[self.ALIAS].cursor() as cur:
            cur.execute("UPDATE curriculum.weeks SET title='Week 1' WHERE id='WEEK-B-LIVE-1'")
            cur.execute("""UPDATE curriculum.components SET type='live_session',
                settings_json='{"sessionDate":"2026-11-09"}'::jsonb
                WHERE module_catalogue_id=ANY(%s)""",
                [[self.LIVE_MOD, self.ARCHIVED_MOD, self.PROGRAMME_MOD]])

    def test_training_keeps_live_weeks_and_exact_archived_history(self):
        from learner_api import dashboard_training

        self._teaching_lectures()
        with connections[self.ALIAS].cursor() as cur, \
             patch.object(dashboard_training.schedule, 'attach_curriculum_slots') as slots:
            modules = dashboard_training.module_rows(cur, [self.LIVE_MOD, self.ARCHIVED_MOD, self.PROGRAMME_MOD])
        weeks = slots.call_args.args[3]
        self.assertEqual({value['id'] for value in weeks.values()}, {
            'WEEK-B-LIVE-1', 'WEEK-B-LIVE-2', 'WEEK-D-HIST-1', 'WEEK-D-HIST-2', 'WEEK-E-HIST-1'})
        for module_id in (self.LIVE_MOD, self.ARCHIVED_MOD, self.PROGRAMME_MOD):
            self.assertEqual(modules[module_id]['educational_session_count'], 1)

    def test_my_learning_counts_visible_lectures_and_retains_programme_history(self):
        from learner_api.my_learning import catalogue_module_rows, apply_catalogue_session_counts

        self._teaching_lectures()
        metadata = {}
        with connections[self.ALIAS].cursor() as cur, \
             patch('learner_api.subject_origins.imported_course_links', return_value={}):
            cur.execute("SELECT count(*) FROM curriculum.components WHERE status='inactive'")
            historical_count = cur.fetchone()[0]
            modules = catalogue_module_rows(cur, [self.LIVE_MOD, self.PROGRAMME_MOD], identity_metadata=metadata)
            # Counts are attached after the native projection, using the visible
            # component identities; catalogue_module_rows supplies metadata only.
            cur.execute(f'''SELECT c.id,c.module_catalogue_id,c.week_id,c.type
                FROM curriculum.components c WHERE c.module_catalogue_id=ANY(%s)
                  AND {visible_child_sql('c')}''', [[self.LIVE_MOD, self.PROGRAMME_MOD]])
            apply_catalogue_session_counts(modules, [
                {'componentId': ident, 'moduleId': module_id, 'weekId': week_id, 'type': kind}
                for ident, module_id, week_id, kind in cur.fetchall()
            ], metadata['weeks'])
            cur.execute("SELECT count(*) FROM curriculum.components WHERE status='inactive'")
            self.assertEqual(cur.fetchone()[0], historical_count)
        self.assertEqual({row[0] for row in metadata['weeks']}, {
            'WEEK-B-LIVE-1', 'WEEK-B-LIVE-2', 'WEEK-E-HIST-1'})
        self.assertEqual(modules[self.LIVE_MOD]['educational_session_count'], 1)
        self.assertEqual(modules[self.PROGRAMME_MOD]['educational_session_count'], 1)

    def test_header_does_not_offer_weeks_left_by_an_earlier_archive(self):
        from learner_api import dashboard_header

        with connections[self.ALIAS].cursor() as cur:
            self._module(cur, 'MOD-WV-GHOST-ONLY')
            self._week(cur, 'WEEK-GHOST-ONLY', 'MOD-WV-GHOST-ONLY', 1, 'Ghost', 'inactive')
        ids = [self.LIVE_MOD, self.ARCHIVED_MOD, 'MOD-WV-GHOST-ONLY']
        with patch.object(dashboard_header, '_effective_plan_ids', return_value=ids), \
             patch.object(dashboard_header.canonical_learning, 'curriculum_module_ids_for', return_value=[]):
            _, modules = dashboard_header.dashboard_modules(SimpleNamespace(), {}, include_coach=False)
        counts = {row['id']: row['week_count'] for row in modules}
        self.assertTrue(counts[self.LIVE_MOD])
        self.assertTrue(counts[self.ARCHIVED_MOD])
        self.assertFalse(counts['MOD-WV-GHOST-ONLY'])

    def test_header_lecture_link_uses_the_live_activity_instead_of_a_ghost(self):
        from learner_api.dashboard_header import lecture_href

        self._teaching_lectures()
        sessions = [{'id': 'synthetic-session', 'moduleId': self.LIVE_MOD,
                     'status': 'scheduled', 'start': '2026-11-09T12:00:00+00:00'}]
        with connections[self.ALIAS].cursor() as cur:
            href = lecture_href(cur, sessions, 'commercial', 101, datetime(2026, 11, 8, tzinfo=timezone.utc))
        self.assertIn('/COMP-B-LIVE-1?', href)


@skipUnless(ENROLMENT_IS_POSTGRES, 'needs PostgreSQL (interval arithmetic, curriculum schema)')
class DefaultAliasReaderPostgresTests(IncidentFixture, TestCase):
    """Readers that query curriculum.* on the `default` alias."""

    ALIAS = 'default'

    def test_printed_training_plan_lists_only_live_weeks_and_components(self):
        from learner_api.training_plan_document import _module_breakdown

        weeks = _module_breakdown([self.LIVE_MOD])[self.LIVE_MOD]
        text = repr(weeks)
        self.assertIn('Live reading', text)
        for ghost in ('Event MasterClass', 'Ghost reading', 'Ghost on live week', 'Removed by author'):
            self.assertNotIn(ghost, text)

    def test_module_shift_pairs_only_live_weeks_and_components(self):
        from learner_api.module_shift import _weeks_with_components

        weeks = _weeks_with_components(self.LIVE_MOD)
        self.assertEqual([week['weekId'] for week in weeks], ['WEEK-B-LIVE-1', 'WEEK-B-LIVE-2'])
        component_ids = [c['componentId'] for week in weeks for c in week.get('components', []) if c.get('componentId')]
        self.assertEqual(component_ids, ['COMP-B-LIVE-1'])
