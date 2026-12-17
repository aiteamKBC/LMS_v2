"""Request-driven input cache. Writes invalidate affected owners in PostgreSQL.

No polling, listener, startup hook or background rebuild. Authorization and the
current caseload are resolved by the caller on every request. Attendance
summaries expire at the next relevant session boundary or business midnight.
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
import hashlib
import importlib
import json
import logging

from django.core.serializers.json import DjangoJSONEncoder
from django.db import connections, DatabaseError, transaction
from django.utils import timezone

VERSION = 1
UK = ZoneInfo('Europe/London')
logger = logging.getLogger(__name__)


def restore(value):
    if isinstance(value,list):
        return [restore(v) for v in value]
    if isinstance(value,dict):
        result={key:restore(v) for key,v in value.items()}
        for key in ('session_date','start_date','end_date'):
            if isinstance(result.get(key),str):
                result[key]=date.fromisoformat(result[key])
        for key in ('scheduled_start','scheduled_end','updated_at'):
            if isinstance(result.get(key),str):
                result[key]=datetime.fromisoformat(result[key])
        for key in ('session_start_time','session_end_time'):
            if isinstance(result.get(key),str):
                result[key]=time.fromisoformat(result[key])
        return result
    return value


def tomorrow(now):
    return datetime.combine(now.astimezone(UK).date()+timedelta(days=1),time.min,UK)


class InputCache:
    def __init__(self, profiles, kind, *, now=None):
        self.rows={int(row.id):row for row in profiles}
        self.kind=kind
        self.now=now or timezone.now()
        self.tokens={};self.saved={};self.enabled=False;self.global_revision=0
        from learner_api.journal_sources import enabled
        self.identities={}
        for ident,row in self.rows.items():
            source=getattr(row,'_caseload_source',None)
            identity=[getattr(row,key,None) for key in ('enrolment_id','aptem_id','email','programme_id','learner_type')]
            identity += [getattr(source,key,None) for key in ('id','aptem_id','email','learner_type')]
            identity.append(enabled())
            self.identities[ident]=hashlib.sha256(json.dumps(identity,cls=DjangoJSONEncoder).encode()).hexdigest()
        connection=connections['enrolment']
        if not self.rows or connection.vendor!='postgresql':
            return
        try:
            with connection.cursor() as cursor:
                migration=importlib.import_module('learner_api.migrations.0041_coach_chart_input_cache')
                cursor.execute('''SELECT to_regclass('"Coach".chart_input_cache') IS NOT NULL
                    AND to_regclass('"Coach".chart_input_revision') IS NOT NULL
                    AND (SELECT count(*) FROM pg_trigger WHERE NOT tgisinternal AND tgenabled='O'
                      AND tgname ~ '^coach_chart_event_[0-9]+_(insert|update|delete)$')=%s''',[len(migration.SPECS)*3])
                if not cursor.fetchone()[0]:
                    return
                cursor.execute('''SELECT ids.id,coalesce(r.revision,0),c.revision,c.payload,c.fingerprint,
                        c.valid_until,c.version,coalesce(g.revision,0) FROM unnest(%s::bigint[]) ids(id)
                    LEFT JOIN "Coach".chart_input_revision r ON r.learner_id=ids.id
                    LEFT JOIN "Coach".chart_input_revision g ON g.learner_id=-1
                    LEFT JOIN "Coach".chart_input_cache c ON c.learner_id=ids.id AND c.kind=%s''',[sorted(self.rows),kind])
                for ident,revision,saved_revision,payload,fingerprint,until,version,global_revision in cursor.fetchall():
                    self.global_revision=global_revision
                    self.tokens[ident]=revision
                    if isinstance(payload,str):
                        payload=json.loads(payload)
                    if (version==VERSION and revision==saved_revision and until>self.now
                            and isinstance(payload,dict) and payload.get('identity')==self.identities[ident]
                            and payload.get('global_revision')==global_revision):
                        self.saved[ident]=(restore(payload['value']),fingerprint)
            self.enabled=True
        except DatabaseError:
            # Cache availability never turns source failures into zero metrics.
            logger.warning('Coach chart input cache unavailable; reading scoped sources.')

    def get(self, ident, fingerprint=''):
        found=self.saved.get(ident)
        return found if found is not None and found[1]==fingerprint else None

    def put(self, values, *, fingerprints=None, until=None):
        if not self.enabled or not values:
            return
        rows=[{'id':ident,'revision':self.tokens[ident],'payload':{'identity':self.identities[ident],
               'global_revision':self.global_revision,'value':value},
               'fingerprint':(fingerprints or {}).get(ident,''),
               'until':(until or {}).get(ident,tomorrow(self.now))} for ident,value in values.items()]
        try:
            with transaction.atomic(using='enrolment'), connections['enrolment'].cursor() as cursor:
                cursor.execute('''INSERT INTO "Coach".chart_input_cache
                    (learner_id,kind,revision,version,payload,fingerprint,computed_at,valid_until)
                    SELECT x.id,%s,x.revision,%s,x.payload,x.fingerprint,%s,x.until
                    FROM jsonb_to_recordset(%s::jsonb) x(id bigint,revision bigint,payload jsonb,fingerprint text,until timestamptz)
                    LEFT JOIN "Coach".chart_input_revision r ON r.learner_id=x.id
                    WHERE coalesce(r.revision,0)=x.revision
                      AND coalesce((SELECT revision FROM "Coach".chart_input_revision WHERE learner_id=-1),0)=%s
                    ON CONFLICT (learner_id,kind) DO UPDATE SET revision=excluded.revision,
                        version=excluded.version,payload=excluded.payload,fingerprint=excluded.fingerprint,
                        computed_at=excluded.computed_at,valid_until=excluded.valid_until
                    WHERE "Coach".chart_input_cache.computed_at<=excluded.computed_at''',
                    [self.kind,VERSION,self.now,json.dumps(rows,cls=DjangoJSONEncoder),self.global_revision])
        except DatabaseError:
            logger.warning('Coach chart input cache could not be saved; source result retained.')


def otjh_totals(profiles, *, read_totals=None):
    from learner_api.canonical_learning import otjh_summary_bulk
    cache=InputCache(profiles,'otjh')
    missing=[row for row in profiles if cache.get(int(row.id)) is None]
    values={ident:found[0] for ident,found in cache.saved.items()}
    if missing:
        # Expire at the first upcoming occurrence completion even without a write.
        # The clock check occurs only on a user request, never on a timer.
        # These are source facts. The daily RAG calculation is outside this
        # cache; a new day alone does not require re-reading the whole ledger.
        until={int(row.id):datetime(9999,1,1,tzinfo=UK) for row in missing}
        if cache.enabled:
            with connections['enrolment'].cursor() as cursor:
                cursor.execute('''SELECT r.learner_profile_id,min(o.scheduled_end)
                    FROM curriculum.live_session_learner_attendance r
                    JOIN curriculum.live_session_occurrences o ON o.id=r.occurrence_id
                    WHERE r.learner_profile_id=ANY(%s) AND o.scheduled_end>%s
                    GROUP BY r.learner_profile_id''',[[row.id for row in missing],cache.now])
                until.update({ident:end for ident,end in cursor.fetchall()})
        computed=(read_totals or otjh_summary_bulk)([row.enrolment_id for row in missing])
        fresh={int(row.id):computed.get(row.enrolment_id) for row in missing}
        cache.put(fresh,until=until);values.update(fresh)
    return {row.enrolment_id:values[int(row.id)] for row in profiles}



def attendance_summaries(profiles):
    """Cache summaries, checking only selected external identities on request.

    The external importer has no local event hook. A content digest detects
    inserts, edits and deletions without downloading unchanged register rows.
    """
    import psycopg
    from psycopg.rows import dict_row
    from collections import Counter
    from contextlib import nullcontext
    from coach_api.bulk_register import register_rows
    from learner_api.attendance import _kbc_attendance_connection_string, _normalize_kbc_attendance_row
    from learner_api.student_activity_access import student_activity_available
    from .current import current_attendance

    profiles=[row for row in profiles if row._caseload_source is not None]
    if not profiles:return {}
    cache=InputCache(profiles,'attendance-summary')
    ids={int(row.id):str(row._caseload_source.aptem_id or '').strip() for row in profiles}
    counts=Counter(ids.values())
    eligible={key:row for row in profiles if student_activity_available(key:=ids[int(row.id)]) and counts[key]==1}
    dsn=_kbc_attendance_connection_string() if eligible else ''
    if eligible and not dsn:raise RuntimeError('KBC attendance database is not configured.')
    namespace=hashlib.sha256(dsn.encode()).hexdigest()
    historical=[]
    with psycopg.connect(dsn,row_factory=dict_row,connect_timeout=10) if eligible else nullcontext(None) as conn:
        fingerprints={ident:namespace+':'+key+':'+('ambiguous' if counts[key]>1 else 'ineligible') for ident,key in ids.items()}
        if conn is not None:
            with conn.cursor() as cursor:
                cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                cursor.execute('''SELECT "ID"::text AS aptem_id,
                    md5(string_agg(md5(jsonb_build_array("key","date","Attendance",attendance_status,
                        module,lecture_name,created_at)::text),'' ORDER BY md5(jsonb_build_array(
                        "key","date","Attendance",attendance_status,module,lecture_name,created_at)::text))) AS fingerprint
                    FROM public.kbc_attendance WHERE "ID"::text=ANY(%s)
                      AND "Attendance" IN (0,1) AND "date" IS NOT NULL GROUP BY "ID"::text''',[list(eligible)])
                digests={row['aptem_id']:row['fingerprint'] for row in cursor.fetchall()}
                for key,row in eligible.items():
                    fingerprints[int(row.id)]=namespace+':'+key+':'+digests.get(key,'empty')
                missing_keys=[key for key,row in eligible.items() if cache.get(int(row.id),fingerprints[int(row.id)]) is None]
                if missing_keys:
                    cursor.execute('''SELECT "ID"::text AS aptem_id,"key","date","Attendance",attendance_status,
                        module,lecture_name,created_at AS updated_at FROM public.kbc_attendance
                        WHERE "ID"::text=ANY(%s) AND "Attendance" IN (0,1) AND "date" IS NOT NULL
                        ORDER BY "ID"::text,"date" DESC,"key"''',[missing_keys])
                    for record in cursor.fetchall():
                        row=eligible[record['aptem_id']]
                        historical.append(_normalize_kbc_attendance_row(record,
                            learner_id=row.enrolment_id,learner_name=row.full_name,learner_email=row.email))
    missing=[row for row in profiles if cache.get(int(row.id),fingerprints[int(row.id)]) is None]
    fresh={}
    if missing:
        live=register_rows(missing)
        modules={int(row.id):set() for row in missing}
        with connections['enrolment'].cursor() as cursor:
            cursor.execute('''SELECT learner_id,curriculum_module_id FROM "Learner".learner_training_plan_modules
                WHERE learner_id=ANY(%s)''',[[row.id for row in missing]])
            for ident,module in cursor.fetchall():modules[ident].add(str(module))
        result=current_attendance(missing, inputs=(historical,live,modules))
        until={}
        for row in missing:
            ident=int(row.id)
            boundaries=[value for item in live.get(str(ident),[]) for key in ('scheduled_start','scheduled_end')
                        if (value:=item.get(key)) is not None and value>cache.now]
            until[ident]=min([tomorrow(cache.now),*boundaries])
            fresh[ident]=result.get(str(ident))
        cache.put(fresh,fingerprints=fingerprints,until=until)
    values={int(row.id):fresh[int(row.id)] if int(row.id) in fresh else cache.get(int(row.id),fingerprints[int(row.id)])[0] for row in profiles}
    return {str(ident):value for ident,value in values.items() if value is not None}
