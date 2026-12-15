"""Read-only comparison using the inspected service gateway and actual KBC rows."""
import os
import sys
import json
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from psycopg.conninfo import conninfo_to_dict, make_conninfo

ROOT = Path(__file__).resolve().parents[3]
MODULE = 'MOD-202609211343157699387AACDDCD8A5B'


def attendance_snapshot():
    values = dict(os.environ)
    for line in (ROOT / 'backend/.env').read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and not line.strip().startswith('#'):
            key, value = line.split('=', 1)
            values.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    dsn = values.get('KBC_ATTENDANCE_DATABASE_URL')
    if not dsn:
        options = conninfo_to_dict(values['KBCDATABASE'])
        options['dbname'] = values.get('KBC_ATTENDANCE_DATABASE', 'AiTeamKBC')
        dsn = make_conninfo(**options)
    with psycopg.connect(dsn, row_factory=dict_row, connect_timeout=15,
                         options='-c default_transaction_read_only=on') as db:
        identity = db.execute("SELECT current_database() db,current_setting('transaction_read_only') ro").fetchone()
        assert identity == {'db': 'AiTeamKBC', 'ro': 'on'}
        return db.execute('''SELECT "key","date","Attendance",attendance_status,
            module,lecture_name,created_at AS updated_at FROM public.kbc_attendance
            WHERE "ID"::text=%s AND "Attendance" IN (0,1) AND "date" IS NOT NULL
            ORDER BY "date" DESC,"key"''', ['4002']).fetchall()


def install_attendance_snapshot(rows):
    from learner_api import attendance
    def fetch(*, aptem_id, learner_id, learner_name, learner_email):
        assert str(aptem_id) == '4002'
        return [attendance._normalize_kbc_attendance_row(row, learner_id=learner_id,
            learner_name=learner_name, learner_email=learner_email) for row in rows]
    attendance.fetch_kbc_attendance_rows = fetch


def run():
    snapshot = attendance_snapshot()
    namespace = {'__file__': str(ROOT / '.local/weekly-map-20261210/runtime.py')}
    bootstrap = Path(namespace['__file__']).read_text().split('\ntry:\n    from learner_api')[0]
    exec(compile(bootstrap, 'reviewed_readonly_bootstrap', 'exec'), namespace)
    install_attendance_snapshot(snapshot)
    from learner_api import my_learning as ml, canonical_learning, live_session_progress as live
    from learner_api.models import EnrolmentUser
    from learner_api.journal_sources import learner_journal_reads
    for name in ('read_live_credits', 'read_catalogue_live_credits'):
        if not hasattr(live, name):
            continue
        original = getattr(live, name)
        def capture(*args, _original=original, _name=name, **kwargs):
            result = _original(*args, **kwargs)
            print(json.dumps({'reader': _name, 'credits': [
                {key: value for key, value in row.items() if key in (
                    'componentId', 'moduleId', 'hours', 'timeTrackingSource', 'creditComponentIds')}
                for row in result if row.get('moduleId') == MODULE]}, default=str), flush=True)
            return result
        setattr(live, name, capture)
    try:
        with learner_journal_reads():
            source = EnrolmentUser.all_learners.only(*ml.SOURCE_FIELDS).get(pk=184)
            owner = canonical_learning.require_profile(184)
            result = ml.read_catalogue(source, 'commercial', owner)
            if os.environ.get('PARITY_COMPONENT_DIAGNOSTIC') == '1':
                from learner_api.progress_rules import progress_record_counts_as_achieved
                native = ml.load_context(source, owner)[3]
                ids = {str(c['componentId']) for c in native['components'] if c.get('moduleId') == MODULE}
                print(json.dumps({'completed_components': sorted({str(r['componentId']) for r in native['componentProgress']
                    if str(r.get('componentId')) in ids and progress_record_counts_as_achieved(r)})}))
            print(json.dumps({'summary': result.get('summary'), 'modules': [
                {key: row.get(key) for key in ('id', 'activityCount', 'completedActivityCount',
                    'actualHours', 'ksbProgress')} for row in result['modules']]}, default=str))
            if os.environ.get('PARITY_HOME_DIAGNOSTIC') == '1':
                from learner_api import overview_week
                home = overview_week.read_week(source, home_kind='commercial', home_summary=True)
                progress = home.get('homeProgress', {})
                print(json.dumps({'home': {'homeProgress': {
                    key: value for key, value in progress.items()
                    if key not in ('modules', 'moduleProgress', 'items')
                }}}, default=str))
    finally:
        namespace['db'].rollback()
        namespace['db'].close()


if __name__ == '__main__':
    try:
        assert sys.argv[1:] in (['production'], ['development'])
        run()
    except Exception as error:
        import traceback
        print(json.dumps({'error': type(error).__name__, 'frames': [
            {'file': Path(frame.filename).name, 'line': frame.lineno}
            for frame in traceback.extract_tb(error.__traceback__)[-8:]]}))
        raise SystemExit(1)
