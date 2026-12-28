"""PERF-4: no server-side cursors through Neon's transaction pooler.

Neon "-pooler" hosts run PgBouncer in transaction mode. ``QuerySet.iterator()``
normally opens a server-side cursor (DECLARE ... WITH HOLD) and FETCHes from it
in later transactions. PgBouncer may send a FETCH to a different server
connection, where the cursor does not exist: ``InvalidCursorName``.

Django skips server-side cursors for an alias whose settings carry
``DISABLE_SERVER_SIDE_CURSORS = True`` (``QuerySet.iterator()`` reads it from
``connections[alias].settings_dict``). These tests prove that settings.py sets
it for every pooler alias and leaves direct connections alone.

No database and no network: the real settings module is imported in a child
process with synthetic URLs only. Every database variable settings.py reads is
present in the child (empty when unused), so a local ``backend/.env`` cannot
add a real alias: ``load_env_file`` never overrides a key that already exists.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from django.test import SimpleTestCase

from config.postgres_pooling import neon_transaction_pooler

BACKEND = Path(__file__).resolve().parent.parent

POOLER = 'ep-example-123456-pooler.eu-west-2.aws.neon.tech'
DIRECT = 'ep-example-123456.eu-west-2.aws.neon.tech'

# Every environment name settings.py reads to build a DATABASES alias, plus
# the switches that change which aliases exist.
DATABASE_ENV = (
    'DATABASE_URL', 'DATABASEURL', 'Database_url', 'NEW_ENDPOINT_URL',
    'ENROLMENT_DATABASE_URL',
    'ASSISTANT_CONVERSATIONS_DATABASE_URL', 'TICKETING_DATABASE_URL', 'Database_ticket_system',
    'AUDIT_DATABASE_URL',
    'AUDIT_CLONE_DATABASE_URL', 'LASR-ADUTIOD-CLNE',
    'KBC_ATTENDANCE_DATABASE_URL',
    'security_Database_url', 'SECURITY_TEST_BRANCH_ID',
    'USE_SECURITY_TEST_BRANCH', 'RUN_APP_ON_TEST_BRANCH',
    'DJANGO_USE_SQLITE', 'DB_POOL',
)

# Runs in the child. argv has no "test" or "runserver", like an ECS web or
# worker process, so every production alias is built.
PROBE = r'''
import json, sys
sys.argv = ["settings-probe"]
import config.settings as s
print(json.dumps({
    alias: {
        "engine": cfg["ENGINE"].rsplit(".", 1)[-1],
        "host": cfg.get("HOST") or "",
        "pool": "pool" in (cfg.get("OPTIONS") or {}),
        "disable": cfg.get("DISABLE_SERVER_SIDE_CURSORS"),
    }
    for alias, cfg in s.DATABASES.items()
}))
'''


def url(host, name='neondb'):
    return f'postgresql://synthetic:synthetic@{host}/{name}?sslmode=require'


def built_databases(**overrides):
    """Import config.settings in a fresh interpreter and summarise DATABASES."""
    # Match the child's environment semantics. Windows treats DATABASE_URL
    # and Database_url as one key, including when a blank alias is supplied.
    env = dict(os.environ)
    for key in DATABASE_ENV:
        env[key.upper() if os.name == 'nt' else key] = ''
    env['DJANGO_USE_SQLITE'] = 'false'
    env.pop('DJANGO_SETTINGS_MODULE', None)
    env['PYTHONPATH'] = str(BACKEND)
    if os.name == 'nt':
        # Windows treats environment names case-insensitively; duplicate URL
        # aliases must not overwrite the supplied value with an empty default.
        env = {key.upper(): value for key, value in env.items()}
        overrides = {key.upper(): value for key, value in overrides.items()}
    env.update(overrides)
    child = subprocess.run(
        [sys.executable, '-c', PROBE], cwd=BACKEND, env=env,
        capture_output=True, text=True, timeout=120,
    )
    if child.returncode != 0:
        raise AssertionError(f'settings import failed:\n{child.stderr[-3000:]}')
    return json.loads(child.stdout.strip().splitlines()[-1])


class NeonPoolerHostTests(SimpleTestCase):
    def test_pooler_hosts_are_detected(self):
        for host in (
            POOLER,
            POOLER.upper(),
            POOLER + '.',
            ' ' + POOLER + ' ',
            # Newer Neon hostnames carry a cell label after the endpoint.
            'ep-example-123456-pooler.c-2.eu-west-2.aws.neon.tech',
        ):
            with self.subTest(host=host):
                self.assertTrue(neon_transaction_pooler(host))

    def test_direct_and_lookalike_hosts_are_not_poolers(self):
        for host in (
            DIRECT,
            'ep-example-123456.c-2.eu-west-2.aws.neon.tech',
            '127.0.0.1',
            'localhost',
            'pooler.example.invalid',
            'ep-example-pooler.example.invalid',
            'ep-example-pooler.neon.tech.attacker.invalid',
            'ep-example.eu-west-2-pooler.aws.neon.tech',
            '',
            None,
        ):
            with self.subTest(host=host):
                self.assertFalse(neon_transaction_pooler(host))


class SettingsDatabasesTests(SimpleTestCase):
    """Run the real settings.py with synthetic URLs (one child process each)."""

    url_aliases = {
        # alias: environment name that feeds it
        'enrolment': 'ENROLMENT_DATABASE_URL',
        'assistant_conversations': 'ASSISTANT_CONVERSATIONS_DATABASE_URL',
        'audit': 'AUDIT_DATABASE_URL',
        'audit_clone': 'AUDIT_CLONE_DATABASE_URL',
        'kbc_attendance': 'KBC_ATTENDANCE_DATABASE_URL',
    }

    def assert_cursor_flags(self, databases, expected):
        for alias, (host, disabled) in expected.items():
            with self.subTest(alias=alias):
                self.assertIn(alias, databases)
                self.assertEqual(databases[alias]['engine'], 'postgresql')
                self.assertEqual(databases[alias]['host'], host)
                self.assertIs(databases[alias]['disable'], disabled)

    def test_production_layout_one_pooler_url_covers_default_and_enrolment(self):
        # ECS passes only `Database_url`; `enrolment` falls back to it.
        databases = built_databases(Database_url=url(POOLER))
        self.assert_cursor_flags(databases, {
            'default': (POOLER, True),
            'enrolment': (POOLER, True),
        })
        self.assertTrue(databases['default']['pool'])
        self.assertTrue(databases['enrolment']['pool'])

    def test_every_alias_on_a_pooler_host_disables_server_side_cursors(self):
        overrides = {name: url(POOLER) for name in self.url_aliases.values()}
        # Neon's console offers this one as a psql snippet; settings accepts it.
        overrides['AUDIT_CLONE_DATABASE_URL'] = f"psql '{url(POOLER)}'"
        databases = built_databases(DATABASE_URL=url(POOLER), **overrides)
        expected = {alias: (POOLER, True) for alias in self.url_aliases}
        expected['default'] = (POOLER, True)
        self.assert_cursor_flags(databases, expected)

    def test_direct_hosts_keep_server_side_cursors(self):
        overrides = {name: url(DIRECT) for name in self.url_aliases.values()}
        databases = built_databases(DATABASE_URL=url(DIRECT), **overrides)
        expected = {alias: (DIRECT, False) for alias in self.url_aliases}
        expected['default'] = (DIRECT, False)
        self.assert_cursor_flags(databases, expected)

    def test_each_alias_is_decided_by_its_own_host(self):
        databases = built_databases(
            DATABASE_URL=url(POOLER),
            ENROLMENT_DATABASE_URL=url(DIRECT),
            AUDIT_DATABASE_URL=url(DIRECT),
            KBC_ATTENDANCE_DATABASE_URL=url(POOLER),
        )
        self.assert_cursor_flags(databases, {
            'default': (POOLER, True),
            'enrolment': (DIRECT, False),
            'audit': (DIRECT, False),
            'kbc_attendance': (POOLER, True),
        })

    def test_flag_does_not_depend_on_the_psycopg_pool(self):
        databases = built_databases(DB_POOL='false', Database_url=url(POOLER))
        self.assert_cursor_flags(databases, {
            'default': (POOLER, True),
            'enrolment': (POOLER, True),
        })
        self.assertFalse(databases['default']['pool'])
        self.assertFalse(databases['enrolment']['pool'])

    def test_no_database_url_falls_back_to_sqlite_without_the_flag(self):
        databases = built_databases()
        self.assertEqual(set(databases), {'default'})
        self.assertEqual(databases['default']['engine'], 'sqlite3')
        self.assertIsNone(databases['default']['disable'])


class RawNamedCursorTests(SimpleTestCase):
    """DISABLE_SERVER_SIDE_CURSORS only covers Django querysets.

    A raw psycopg named cursor (``conn.cursor(name=...)``, ``ServerCursor``)
    or a hand-written ``DECLARE ... CURSOR`` bypasses it and fails the same
    way on a -pooler host. Use keyset (primary-key range) pages instead.
    """

    pattern = re.compile(
        # name/scrollable/withhold exist only on psycopg server-side cursors,
        # in any argument position.
        r'\.cursor\(\s*(?:name\b|[rbfu]?["\']|[^()]*?\b(?:name|scrollable|withhold)\s*=)'
        r'|\b(?:Async)?ServerCursor\b'
        # \S+ also covers placeholder names: DECLARE %s / {name} CURSOR.
        r'|\bDECLARE\s+\S+\s+(?:BINARY\s+)?(?:(?:A|IN)SENSITIVE\s+)?(?:NO\s+)?(?:SCROLL\s+)?CURSOR\b',
        re.IGNORECASE,
    )

    def test_pattern_catches_named_cursor_forms(self):
        caught = (
            'conn.cursor(name="c")',
            "conn.cursor('c')",
            'conn.cursor(f"c_{n}")',
            'conn.cursor(\n    name=label,\n)',
            'conn.cursor(row_factory=dict_row, name=label)',
            'conn.cursor(label, withhold=True)',
            'psycopg.ServerCursor(conn, "c")',
            'AsyncServerCursor(conn, "c")',
            'DECLARE c NO SCROLL CURSOR WITH HOLD FOR SELECT 1',
            'DECLARE "c" BINARY CURSOR FOR SELECT 1',
            'DECLARE %s CURSOR FOR SELECT 1',
            'DECLARE {name}\n  CURSOR FOR SELECT 1',
        )
        allowed = (
            'connection.cursor()',
            'with connection.cursor() as cursor:',
            'conn.cursor(row_factory=dict_row)',
            'cursor.execute("SELECT name FROM t")',
            'DECLARE r RECORD;',
        )
        for text in caught:
            with self.subTest(caught=text):
                self.assertIsNotNone(self.pattern.search(text))
        for text in allowed:
            with self.subTest(allowed=text):
                self.assertIsNone(self.pattern.search(text))

    def test_no_raw_named_cursors_in_application_code(self):
        found = []
        for path in sorted(BACKEND.rglob('*.py')):
            name = path.name
            if name.startswith('test') or name.endswith(('_test.py', 'tests.py')):
                continue
            if any(part in {'node_modules', '.venv', 'venv', 'site-packages', 'scripts'} for part in path.parts):
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            # Whole file, not line by line: ``cursor(\n    name=...)`` and SQL
            # split over lines must be caught too.
            for match in self.pattern.finditer(text):
                number = text.count('\n', 0, match.start()) + 1
                line = text.splitlines()[number - 1]
                found.append(f'{path.relative_to(BACKEND)}:{number}: {line.strip()[:120]}')
        self.assertEqual(found, [], 'Named/server-side cursors bypass DISABLE_SERVER_SIDE_CURSORS:\n' + '\n'.join(found))
