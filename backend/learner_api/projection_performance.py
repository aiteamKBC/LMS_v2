"""Low-overhead, PII-free timing for learner read projections."""
from contextlib import ExitStack, contextmanager, nullcontext
from contextvars import ContextVar
from functools import wraps
from ipaddress import ip_address
import hashlib
import inspect
import logging
import os
import sys
from time import perf_counter, thread_time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from django.conf import settings
from django.db import connections


log = logging.getLogger(__name__)


class ProjectionPerformance:
    def __init__(self, projection, *, kind, learner_id, section=None):
        self.projection = projection
        self.kind = kind
        self.learner_id = learner_id
        self.section = section
        self.started = perf_counter()
        self.query_count = 0
        self.db_seconds = 0.0
        self.query_count_by_alias = {}
        self.db_seconds_by_alias = {}
        self.stages = {}
        self.current_stage = 'source'
        self.failed_stage = None
        # Kept out of the normal performance payload.  These fields are used
        # only by a caught DatabaseError so the runtime log can identify the
        # exact statement without recording its parameters.
        self.failed_query_alias = None
        self.failed_statement = None
        self.failed_sqlstate = None
        # Expensive statement/caller inventory is opt-in for the isolated,
        # read-only local measurement process only. Normal requests keep the
        # previous aggregate-only collector.
        self.collect_inventory = os.environ.get('LMS_DASHBOARD_QUERY_INVENTORY') == '1'
        self.query_inventory = {}

    def _inventory_identity(self, alias, sql):
        statement = ' '.join(str(sql).split())
        fingerprint = hashlib.sha256(statement.encode('utf-8')).hexdigest()[:16]
        caller = 'unknown'
        backend_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for frame in inspect.stack(context=0)[2:]:
            filename = os.path.abspath(frame.filename)
            if (filename.startswith(backend_root)
                    and os.sep + '.venv' + os.sep not in filename
                    and filename != os.path.abspath(__file__)):
                caller = f'{os.path.relpath(filename, backend_root)}:{frame.lineno}:{frame.function}'
                break
        key = (alias, fingerprint, caller, self.current_stage)
        return key, statement, fingerprint, caller

    def execute_for(self, alias, execute, sql, params, many, context):
        started = perf_counter()
        inventory = self._inventory_identity(alias, sql) if self.collect_inventory else None
        returned_rows = None
        try:
            result = execute(sql, params, many, context)
            cursor = context.get('cursor') if isinstance(context, dict) else None
            candidate = getattr(cursor, 'rowcount', None)
            returned_rows = candidate if isinstance(candidate, int) and candidate >= 0 else None
            return result
        except Exception as error:
            if self.failed_statement is None:
                self.failed_query_alias = alias
                self.failed_statement = ' '.join(str(sql).split())
                candidate = error
                while candidate is not None and self.failed_sqlstate is None:
                    self.failed_sqlstate = (
                        getattr(candidate, 'sqlstate', None)
                        or getattr(candidate, 'pgcode', None)
                        or getattr(getattr(candidate, 'diag', None), 'sqlstate', None)
                    )
                    candidate = getattr(candidate, '__cause__', None)
            raise
        finally:
            elapsed = perf_counter() - started
            self.query_count += 1
            self.db_seconds += elapsed
            self.query_count_by_alias[alias] = self.query_count_by_alias.get(alias, 0) + 1
            self.db_seconds_by_alias[alias] = self.db_seconds_by_alias.get(alias, 0.0) + elapsed
            if inventory is not None:
                key, statement, fingerprint, caller = inventory
                row = self.query_inventory.setdefault(key, {
                    'fingerprint': fingerprint, 'alias': alias,
                    'caller': caller, 'stage': self.current_stage,
                    # SQL parameters are intentionally excluded. Static SQL is
                    # bounded so a diagnostic log cannot grow without limit.
                    'statement': statement[:2000], 'count': 0,
                    'cumulative_seconds': 0.0, 'returned_rows': 0,
                    'returned_rows_unknown': 0,
                })
                row['count'] += 1
                row['cumulative_seconds'] += elapsed
                if returned_rows is None:
                    row['returned_rows_unknown'] += 1
                else:
                    row['returned_rows'] += returned_rows

    def execute(self, execute, sql, params, many, context):
        """Backwards-compatible wrapper used by focused unit tests."""
        return self.execute_for('unknown', execute, sql, params, many, context)

    def wrapper(self, alias):
        def execute(execute_sql, sql, params, many, context):
            return self.execute_for(alias, execute_sql, sql, params, many, context)
        return execute

    @contextmanager
    def stage(self, name):
        previous = self.current_stage
        self.current_stage = name
        started = perf_counter()
        try:
            yield
        except Exception:
            self.failed_stage = name
            raise
        finally:
            self.stages[name] = self.stages.get(name, 0.0) + perf_counter() - started
            self.current_stage = previous

    def fields(self):
        fields = {
            'projection': self.projection,
            'kind': self.kind,
            'learner_id': self.learner_id,
            'section': self.section or '',
            'duration_ms': round((perf_counter() - self.started) * 1000, 2),
            'query_count': self.query_count,
            'db_duration_ms': round(self.db_seconds * 1000, 2),
            'query_count_by_alias': dict(sorted(self.query_count_by_alias.items())),
            'db_duration_ms_by_alias': {
                alias: round(seconds * 1000, 2)
                for alias, seconds in sorted(self.db_seconds_by_alias.items())
            },
            'stage_durations_ms': {
                name: round(seconds * 1000, 2) for name, seconds in self.stages.items()
            },
        }
        if self.collect_inventory:
            fields['query_inventory'] = [{
                **{key: value for key, value in row.items() if key != 'cumulative_seconds'},
                'cumulative_ms': round(row['cumulative_seconds'] * 1000, 3),
            } for row in sorted(self.query_inventory.values(),
                key=lambda item: (-item['cumulative_seconds'], item['fingerprint'], item['caller']))]
        return fields

    def emit(self, *, status='ok'):
        log.info('learner_projection_perf %s', {**self.fields(), 'status': status})


@contextmanager
def measure_projection(projection, *, kind, learner_id, section=None):
    measurement = ProjectionPerformance(
        projection, kind=kind, learner_id=learner_id, section=section,
    )
    # Learner projections deliberately span the enrolment and default aliases.
    # Measuring one alias made the diagnostic query count look materially lower
    # than the work the request actually performed.
    with ExitStack() as stack:
        for connection in connections.all():
            stack.enter_context(connection.execute_wrapper(measurement.wrapper(connection.alias)))
        try:
            yield measurement
        except Exception:
            measurement.emit(status='error')
            raise
        else:
            measurement.emit()


# The existing stage/execute-wrapper mechanism, opt-in for one local request.
# No SQL, parameters, identities or response values enter this context.
_local_projection = ContextVar('local_projection_stages', default=None)
LOCAL_STAGES = frozenset({
    'dispatch', 'source', 'owner', 'profile', 'assignments', 'ledger',
    'ledger_read', 'ledger_reconcile', 'ledger_completion', 'module_metadata',
    'native_learning', 'native_progress', 'native_content', 'native_quizzes',
    'retained_quizzes', 'attendance_completion', 'live_credits', 'memberships',
    'subject_metadata', 'replacement_settings', 'activity_dates', 'historical_facts',
    'historical_placements', 'card_aggregation', 'module_hours', 'covers',
    'programme_hours', 'upcoming', 'serialize', 'replacement_reconcile', 'other',
    # Home summary (local trace only).
    'identity', 'canonical_hours', 'progress_entries', 'plan_resolution', 'week_summary',
    'programme_dates', 'submissions', 'attendance_register', 'module_progress',
})


def projection_stage(name):
    """Request-local stages; disabled callers allocate no timing/SQL collector."""
    measurement = _local_projection.get()
    return measurement.stage(name) if measurement is not None else nullcontext()


LOCAL_OPERATIONS = frozenset({
    'kbc_total', 'kbc_connect', 'kbc_execute', 'kbc_fetch', 'kbc_decode',
    'attendance_schedule', 'attendance_sources', 'teams_reports', 'attendance_roster',
    'attendance_profiles', 'attendance_associations', 'teams_occurrences', 'teams_evidence', 'reviewed_links',
    'identity_rules', 'identity_matching', 'attendance_recovery', 'attendance_catchups',
    'attendance_confirmations', 'attendance_recorded', 'attendance_corrections',
    'shared_series', 'credit_projection', 'assignment_placement', 'assignment_query', 'other',
    # Whether module progress reused the caller's lecture register (Home P1).
    'module_credits_register_reused', 'module_credits_register_built',
    # Caseload rollups that read the saved register instead (employer).
    'module_credits_compact',
})


def projection_operation(name):
    """Independent exclusive operation wall/CPU timing under the local gate.

    Operations do not subtract time from the existing parent stage totals.
    Non-CPU wall time can include I/O or scheduling; it is not server SQL time.
    """
    measurement = _local_projection.get()
    return measurement.operation(name) if measurement is not None else nullcontext()


def projection_call(name, function, *args, **kwargs):
    with projection_operation(name):
        return function(*args, **kwargs)


def _local_trace_allowed(request):
    # A request header/query cannot enable diagnostics. Require an explicitly
    # opted-in DEBUG runserver process bound to, and accessed on, loopback.
    if os.environ.get('LMS_MY_LEARNING_TRACE') != '1' or not settings.DEBUG or 'runserver' not in sys.argv:
        return False
    try:
        peer = ip_address(request.META.get('REMOTE_ADDR', ''))
        server = request.META.get('SERVER_NAME', '').strip('[]').lower()
        host = urlsplit('//'+request.META.get('HTTP_HOST', server))
        return (peer.is_loopback and server in {'localhost','127.0.0.1','::1'}
                and host.hostname in {'localhost','127.0.0.1','::1'} and not host.username)
    except (ValueError, TypeError):
        return False


class LocalProjectionPerformance(ProjectionPerformance):
    """Bounded exclusive stage timings, using the existing SQL wrapper hook.

    execute time is client driver wall time, not PostgreSQL execution time.
    Thread CPU outside execute includes Python and C extensions (e.g. fetch
    decoding). Unattributed wall time may include acquisition, fetch, direct
    psycopg calls, cache I/O or scheduling; it is never labelled Python time.
    """
    def __init__(self, request_id, label=None):
        self.request_id = str(UUID(str(request_id)))
        self.label = label
        self.rows = {}
        self.frames = []
        self.operation_rows = {}
        self.operation_frames = []
        self.started = perf_counter()

    def _row(self, name):
        return self.rows.setdefault(name, {'elapsed':0.0, 'cpu':0.0, 'execute_cpu':0.0, 'database':{}})

    @contextmanager
    def stage(self, name):
        name = name if name in LOCAL_STAGES else 'other'
        frame = {'name':name,'start':perf_counter(),'cpu_start':thread_time(),'children':0.0,'child_cpu':0.0}
        self.frames.append(frame)
        try:
            yield
        finally:
            elapsed,cpu = perf_counter()-frame['start'],thread_time()-frame['cpu_start']
            self.frames.pop()
            row = self._row(name)
            row['elapsed'] += max(0.0,elapsed-frame['children'])
            row['cpu'] += max(0.0,cpu-frame['child_cpu'])
            if self.frames:
                self.frames[-1]['children'] += elapsed
                self.frames[-1]['child_cpu'] += cpu

    @contextmanager
    def operation(self, name):
        name = name if name in LOCAL_OPERATIONS else 'other'
        row = self.operation_rows.setdefault(name, {'elapsed':0.0, 'inclusive_elapsed':0.0, 'cpu':0.0, 'calls':0, 'failures':0, 'sql_calls':0, 'execute_seconds':0.0, 'execute_cpu':0.0})
        frame = {'row':row, 'start':perf_counter(), 'cpu':thread_time(), 'children':0.0, 'child_cpu':0.0}
        self.operation_frames.append(frame)
        row['calls'] += 1
        try:
            yield
        except BaseException:
            row['failures'] += 1
            raise
        finally:
            elapsed, cpu = perf_counter()-frame['start'], thread_time()-frame['cpu']
            self.operation_frames.pop()
            row['inclusive_elapsed'] += elapsed
            row['elapsed'] += max(0.0, elapsed-frame['children'])
            row['cpu'] += max(0.0, cpu-frame['child_cpu'])
            if self.operation_frames:
                self.operation_frames[-1]['children'] += elapsed
                self.operation_frames[-1]['child_cpu'] += cpu

    def execute_for(self, alias, execute, sql, params, many, context):
        row = self._row(self.frames[-1]['name'] if self.frames else 'dispatch')
        # Aliases originate only in configured Django wrappers; cap collector
        # growth even for an unusual dynamically configured connection set.
        if alias not in row['database'] and len(row['database']) >= 16:
            alias = 'other'
        database = row['database'].setdefault(alias, {'calls':0,'seconds':0.0})
        started,cpu_started = perf_counter(),thread_time()
        try:
            return execute(sql,params,many,context)
        finally:
            elapsed, cpu = perf_counter()-started, thread_time()-cpu_started
            database['calls'] += 1
            database['seconds'] += elapsed
            row['execute_cpu'] += cpu
            if self.operation_frames:
                operation = self.operation_frames[-1]['row']
                operation['sql_calls'] += 1
                operation['execute_seconds'] += elapsed
                operation['execute_cpu'] += cpu


    def emit(self):
        stages=[]
        for name,row in self.rows.items():
            execute = sum(item['seconds'] for item in row['database'].values())
            processing_cpu = max(0.0,row['cpu']-row['execute_cpu'])
            stages.append({
                'stage':name,'elapsed_ms':round(row['elapsed']*1000,3),
                'processing_cpu_ms':round(processing_cpu*1000,3),
                'unattributed_wall_ms':round(max(0.0,row['elapsed']-execute-processing_cpu)*1000,3),
                'database':[{'alias':alias,'sql_calls':item['calls'],'client_execute_ms':round(item['seconds']*1000,3)}
                    for alias,item in sorted(row['database'].items())],
                'connection_acquisition_ms':'UNMEASURED',
                'postgresql_server_execution_ms':'UNMEASURED',
            })
        log.info('projection_stage %s', {'request_id':self.request_id,
            **({'projection':self.label} if self.label else {}),
            'elapsed_ms':round((perf_counter()-self.started)*1000,3),
            'serialization_ms':round(self.rows['serialize']['elapsed']*1000,3) if 'serialize' in self.rows else 'UNMEASURED',
            'stages':stages,
            'operations':[{'operation':name, 'calls':row['calls'], 'failures':row['failures'],
                'elapsed_ms':round(row['elapsed']*1000,3), 'inclusive_elapsed_ms':round(row['inclusive_elapsed']*1000,3), 'thread_cpu_ms':round(row['cpu']*1000,3),
                'processing_cpu_ms':round(max(0.0,row['cpu']-row['execute_cpu'])*1000,3),
                'django_sql_calls':row['sql_calls'], 'django_client_execute_ms':round(row['execute_seconds']*1000,3),
                'non_cpu_wall_ms':round(max(0.0,row['elapsed']-row['cpu'])*1000,3),
                'unwrapped_wall_ms':round(max(0.0,row['elapsed']-row['execute_seconds']
                    -max(0.0,row['cpu']-row['execute_cpu']))*1000,3)}
                for name,row in sorted(self.operation_rows.items())]})


def local_catalogue_trace(view):
    """Wrap authorization through serialization for the initial catalogue only."""
    @wraps(view)
    def wrapped(request,*args,**kwargs):
        if kwargs.get('subject_id') is not None or kwargs.get('resource') is not None or not _local_trace_allowed(request):
            return view(request,*args,**kwargs)
        return _run_local_trace(view, request, args, kwargs)
    return wrapped


def _run_local_trace(view, request, args, kwargs, label=None):
    try:
        request_id = str(UUID(str(getattr(request,'request_id',''))))
    except (ValueError,TypeError,AttributeError):
        request_id = str(uuid4())
    measurement = LocalProjectionPerformance(request_id, label)
    token = _local_projection.set(measurement)
    try:
        with ExitStack() as stack:
            for connection in connections.all():
                stack.enter_context(connection.execute_wrapper(measurement.wrapper(connection.alias)))
            with measurement.stage('dispatch'):
                return view(request,*args,**kwargs)
    finally:
        _local_projection.reset(token)
        measurement.emit()


def local_home_summary_trace(view):
    """Temporary local phase timing for overview-week?section=home-summary.

    Same gate as the catalogue trace: LMS_MY_LEARNING_TRACE=1, DEBUG, runserver,
    loopback. Disabled, it calls the view unchanged. Emits one
    ``projection_stage`` line (no learner data) after the response is built.
    """
    @wraps(view)
    def wrapped(request,*args,**kwargs):
        if request.GET.get('section') != 'home-summary' or not _local_trace_allowed(request):
            return view(request,*args,**kwargs)
        return _run_local_trace(view, request, args, kwargs, label='overview-week:home-summary')
    return wrapped
