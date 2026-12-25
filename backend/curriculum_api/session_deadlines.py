"""Choose the next scheduled pass from saved work, in UTC, on every weekday."""
import logging
import os

from django.db import connection, transaction
from django.db.models import BooleanField, Case, DateTimeField, Func, Min, Value, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Coalesce, Greatest, Now
from django.utils import timezone

from coach_api import graph_delivery, graph_wakeup
from .models import CurriculumVideoImport
from .recording_retry import KINDS, STATES, without_held_transfers

logger = logging.getLogger(__name__)
ACTIVE = 60
HEARTBEAT = 12 * 60


def next_batch():
    # A missing runtime or disabled event inbox still needs the legacy discovery cadence.
    with connection.cursor() as cursor:
        cursor.execute("""SELECT events_on, least(
            next_sweep, CASE WHEN graph_on THEN next_renewal END,
            (SELECT min(next_attempt_at) FROM curriculum.session_result_jobs
             WHERE state='queued' OR (state='failed' AND attempts<8)),
            (SELECT min(next_attempt_at)+interval '2 hours' FROM curriculum.session_result_jobs
             WHERE state='running'),
            (SELECT min(due_at) FROM "Feedback".lecture_events WHERE completed_at IS NULL),
            (SELECT min(greatest(due_at,lease_until)) FROM "Feedback".series_refresh WHERE %s),
            (SELECT min(coalesce(lease_until,now())) FROM curriculum_video_import
             WHERE target_kind='video_health' AND scope->>'enabled'='true' AND %s),
            (SELECT now() FROM curriculum_video_import WHERE
                (target_kind='live_collection' AND status IN ('queued','processing') AND %s)
                OR (target_kind='tutor_video_job' AND status='reserved'
                    AND scope->>'state' IN ('launching','running') AND %s) LIMIT 1))
            FROM "Feedback".lecture_runtime WHERE singleton""",
            [graph_delivery.curriculum_enabled(), dispatch_enabled(),
             os.environ.get('BUNNY_STREAM_ENABLED', '').lower() in ('true', '1', 'yes'), dispatch_enabled()])
        row = cursor.fetchone()
    if not row or not row[0]:
        return ACTIVE
    from coach_api.recordings_bunny import enabled as coach_uploads_enabled
    kinds = KINDS if coach_uploads_enabled() else ('live_session',)
    transfers = without_held_transfers(CurriculumVideoImport.objects.filter(
        target_kind__in=kinds, status__in=STATES))
    retry = KeyTextTransform.from_lookup('scope__recording_retry__next_at')
    # PostgreSQL 16+ can validate legacy JSON timestamps without raising on a bad row.
    if connection.pg_version >= 160000:
        valid = Func(retry, Value('timestamptz'), function='pg_input_is_valid', output_field=BooleanField())
        retry = Case(When(valid, then=retry))
    # No lease and no backoff means runnable now. MIN skips NULLs.
    transfer = transfers.aggregate(due=Min(Coalesce(
        Greatest('lease_until', Cast(retry, DateTimeField())), Now())))['due']
    now = timezone.now()
    return max(ACTIVE, min([graph_wakeup.RECOVERY_SECONDS] +
                           [(due-now).total_seconds() for due in (row[1], transfer) if due]))


def dispatch_enabled():
    return os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() == 'true'


def media_saved(sender, instance, created, raw, using, update_fields, **kwargs):
    if raw or not graph_wakeup.enabled():
        return
    if instance.target_kind not in (*KINDS, 'live_collection', 'tutor_video_job', 'tutor_media'):
        return
    if update_fields and not {'status', 'scope'}.intersection(update_fields):
        return
    state = (instance.scope or {}).get('state')
    if instance.status == 'failed' or state in ('failed', 'review_required'):
        if dispatch_enabled():
            transaction.on_commit(lambda: _incident(using), using=using)
    elif created or instance.status == 'queued' or state == 'uploaded':
        graph_wakeup.notify('session', using=using)


def _incident(using):
    from .recording_health import CONTROL_ID, CONTROL_KIND
    from datetime import timedelta
    # Coalesce bursts and never shorten a publisher's in-flight two-minute lease.
    try:
        with transaction.atomic(using=using):
            control = CurriculumVideoImport.objects.using(using).select_for_update().filter(
                pk=CONTROL_ID, target_kind=CONTROL_KIND, scope__enabled=True).first()
            if not control:
                return
            now = timezone.now()
            if control.scope.get('publishing') and control.lease_until and control.lease_until > now:
                if not control.scope.get('incident_pending'):
                    control.scope = {**control.scope, 'incident_pending': True}
                    control.save(using=using, update_fields=['scope'])
                return
            due = max(now, control.updated_at + timedelta(minutes=1))
            if control.lease_until and control.lease_until > due:
                control.lease_until = due
                control.save(using=using, update_fields=['lease_until'])
                graph_wakeup.notify('session', using=using)
    except Exception as exc:
        logger.warning('Video incident report deferred (%s).', type(exc).__name__)
