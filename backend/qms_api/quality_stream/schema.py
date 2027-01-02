"""Run just the video extension on the default database. Never run global migrate."""
from hashlib import sha256
from importlib import import_module
import os

from django.db import connections, transaction
from django.db.migrations.state import ProjectState

APP = 'quality_stream'
NAME = '0001_quality_hub_video'
STAMP = APP + '.' + NAME
spec = import_module('.migrations.' + NAME, __package__)
PRODUCTION = 'br-lucky-resonance-abhjt0li'
HISTORY = ('0001_initial', '0002_review_rubrics', '0003_coachqualityassignment_iqareviewwork_and_more',
           '0004_iqamomentanalysis_iqamomentdecision_and_more', '0005_teachinganalysis')
# Canonical PG18 definitions of the extension only. No OIDs, user data or ACLs.
EXPECTED = '04d1bf33d64667a467b7107f5a3dec109379e542b157b12228f43013b539986b'


class SafetyError(Exception):
    pass


def require(value, message):
    if not value:
        raise SafetyError(message)


def target(c):
    name, branch, address, version = c.execute("""
        SELECT current_database(), current_setting('neon.branch_id',true),
               host(inet_server_addr()),current_setting('server_version_num')::int/10000
    """).fetchone()
    require(version == 18, 'Expected PostgreSQL 18.')
    if branch:
        return f'{branch}/{name}'
    require(address in ('127.0.0.1', '::1') and name == 'qh_foundation_test'
            and c.info.host in ('127.0.0.1','::1'), 'Unrecognized database target.')
    return 'loopback/qh_foundation_test'


def fingerprint(c):
    # Consistent deparsing irrespective of the login's search path.
    rows = c.execute("""
        WITH owned AS (
            SELECT oid, relname FROM pg_class WHERE relnamespace='quality_hub'::regnamespace
            AND relname::text=ANY(%s) AND relkind='r'
        )
        SELECT 'column',r.relname::text, a.attnum::text, a.attname::text,
            format_type(a.atttypid,a.atttypmod),a.attnotnull::text,a.attgenerated::text,
            coalesce(pg_get_expr(d.adbin,d.adrelid),'')
        FROM owned r JOIN pg_attribute a ON a.attrelid=r.oid
        LEFT JOIN pg_attrdef d ON d.adrelid=r.oid AND d.adnum=a.attnum
        WHERE a.attnum>0 AND NOT a.attisdropped
        UNION ALL SELECT 'key',r.relname::text,k.conname::text,pg_get_constraintdef(k.oid),
            k.convalidated::text,k.conenforced::text,'','' FROM owned r
            JOIN pg_constraint k ON k.conrelid=r.oid
        UNION ALL SELECT 'index',r.relname::text,pg_get_indexdef(i.indexrelid),i.indisvalid::text,
            i.indisready::text,i.indislive::text,'','' FROM owned r JOIN pg_index i ON i.indrelid=r.oid
        UNION ALL SELECT 'trigger',r.relname::text,t.tgname::text,pg_get_triggerdef(t.oid),
            t.tgenabled::text,'','','' FROM owned r JOIN pg_trigger t ON t.tgrelid=r.oid
            WHERE NOT t.tgisinternal
        UNION ALL SELECT 'function',p.proname::text,pg_get_functiondef(p.oid),'','','','',''
            FROM pg_proc p WHERE p.pronamespace='quality_hub'::regnamespace AND p.proname::text=ANY(%s)
    """, (list(spec.TABLES),list(spec.FUNCTIONS))).fetchall()
    return sha256(repr(sorted(rows)).encode('utf-8')).hexdigest()


def inspect(c):
    names = dict(c.execute("""
        SELECT relname::text,obj_description(oid,'pg_class') FROM pg_class
        WHERE relnamespace=to_regnamespace('quality_hub') AND relkind IN ('r','p')
    """).fetchall())
    require(set(spec.BASE) <= names.keys(), 'Baseline absent or incomplete. No schema bootstrap.')
    require(c.execute("""SELECT count(*) FROM quality_hub._quality_hub_namespace
        WHERE id=1 AND application='kbc-quality-hub'""").fetchone() == (1,), 'Wrong namespace.')
    hist = c.execute("""SELECT app,name FROM quality_hub.django_migrations
        WHERE app IN ('quality','quality_stream') ORDER BY app,name""").fetchall()
    require(tuple(n for app,n in hist if app=='quality') == HISTORY, 'Review Quality migration history.')
    applied = [n for app,n in hist if app==APP]
    present = names.keys() & set(spec.TABLES)
    funcs = c.execute("""SELECT count(*) FROM pg_proc WHERE pronamespace='quality_hub'::regnamespace
        AND proname::text=ANY(%s)""", (list(spec.FUNCTIONS),)).fetchone()[0]
    if not applied and not present and not funcs:
        require(set(names)==set(spec.BASE), 'Unexpected tables. Reconcile the schema before applying.')
        return 'pending'
    require(applied == [NAME] and len(present)==len(spec.TABLES)
            and all(names[t]==STAMP for t in present) and funcs==len(spec.FUNCTIONS),
            'Partial, unowned or conflicting installation. No automatic repair.')
    require(fingerprint(c)==EXPECTED, 'Schema definition mismatch. Review changes.')
    return 'installed'


def run(action='plan', confirm='', production_release=False):
    require(action in ('plan','apply','rehearse','revert'), 'Unknown action.')
    db = connections['default']
    require(db.vendor=='postgresql' and not db.in_atomic_block and db.get_autocommit(),
            'A dedicated PostgreSQL command is required.')
    with transaction.atomic(using='default', durable=True):
        c = db.connection
        if action == 'plan':
            c.execute('SET TRANSACTION READ ONLY')
        c.execute('SET LOCAL search_path=pg_catalog')
        c.execute("SET LOCAL lock_timeout='2s'")
        c.execute("SET LOCAL statement_timeout='30s'")
        ident = target(c)
        if action != 'plan':
            require(ident==confirm==os.environ.get('QUALITY_HUB_SCHEMA_TARGET'),
                    'Explicit matching --target and QUALITY_HUB_SCHEMA_TARGET required.')
            if ident.split('/')[0] == PRODUCTION:
                require(ident==PRODUCTION+'/neondb' and action=='apply' and production_release
                        and os.getenv('QUALITY_HUB_PRODUCTION_RELEASE')==STAMP,
                        'Production changes are locked.')
            require(c.execute('SELECT pg_try_advisory_xact_lock(441037,2812)').fetchone()[0],
                    'Another Quality Hub migration is running.')
        state=inspect(c)
        if action=='plan':
            return f'{ident} | {state} | 14 video tables | read only'
        if (action=='apply' and state=='installed') or (action=='revert' and state=='pending'):
            return f'{ident} | {state} | no change'
        migration=spec.Migration(NAME,APP)
        previous=ProjectState()
        if action=='revert':
            for table in spec.TABLES:
                # Constants from this versioned migration, never from an operator.
                c.execute(f'LOCK TABLE quality_hub.{table} IN ACCESS EXCLUSIVE MODE')
                require(not c.execute(f'SELECT EXISTS (SELECT 1 FROM quality_hub.{table})').fetchone()[0],
                        'Nonempty extension. Reversal refused.')
            require(inspect(c)=='installed', 'Unexpected installation.')
            with db.schema_editor(atomic=False) as editor:
                migration.unapply(previous,editor)
            require(c.execute('DELETE FROM quality_hub.django_migrations WHERE app=%s AND name=%s',
                              (APP,NAME)).rowcount==1, 'History conflict.')
            require(inspect(c)=='pending','Reverse validation failed.')
            return f'{ident} | reverted empty extension'
        require(state=='pending','Rehearsal requires a clean baseline.')
        with db.schema_editor(atomic=False) as editor:
            migration.apply(previous,editor)
        if action=='rehearse':
            # Skip inserting a history ID. Sequences do not roll back.
            require(fingerprint(c)==EXPECTED,'Unexpected DDL result.')
            transaction.set_rollback(True,using='default')
            return f'{ident} | DDL checked and rolled back'
        c.execute('INSERT INTO quality_hub.django_migrations(app,name,applied) VALUES (%s,%s,now())',
                  (APP, NAME))
        require(inspect(c)=='installed', 'Extension validation failed.')
        return f'{ident} | installed and verified'
