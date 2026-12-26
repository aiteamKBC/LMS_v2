"""Report terminal lecture processing holds without blocking media processing.

The existing import journal retains the receipt. A portal-side transaction
lock protects against concurrent dispatch and a crash between the two commits.
No media, learner, task ARN, provider message or signed link enters the portal.
"""
from datetime import timedelta
import hashlib
import json
import logging
import os
import re
import uuid

from django.db import connections, transaction
from django.db.models import Q
from django.utils import timezone

from .models import CurriculumVideoImport as Import
from .tutor_video_jobs import JOB_KIND, JOURNAL_STATUS
from .tutor_video_policy import binding, instant

logger = logging.getLogger(__name__)
PORTAL = 'assistant_conversations'
SOURCE = 'lms_montage_server'
CONTROL = uuid.uuid5(uuid.NAMESPACE_URL, 'lms:montage-alerts:v1')
CONTROL_KIND = 'montage_alerts'
TEAM = 'Ai Team'
GUIDANCE = {
    'processor_image_missing': 'The processor image could not be pulled. Check the pinned digest and ECR retention before dispatch.',
    'processing_retries_exhausted': 'Processing retries exhausted. Check ECS startup and encoder evidence before retrying.',
    'shared_content_not_confirmed': 'Shared content was not verified. Review the layout and screen detection rules. Keep the privacy hold.',
    'prepared_video_frame_metadata_changed': 'The rendered frame metadata changed. Check the encoder timeline and validate the complete file.',
    'processor_memory_limit_or_forced_stop': 'The task was killed. Inspect memory and termination records before changing resource limits.',
    'processor_progress_or_time_limit': 'Processing exceeded its time allowance. Check the last completed stage.',
    'processor_disk_space_exhausted': 'The processing task ran out of storage. Check available temporary storage.',
    'launch_confirmation_expired': 'Task startup was not confirmed. Establish whether the task is still running before retrying.',
}


def operator(login_id, cursor):
    from login.models import LoginAccount
    user = LoginAccount.objects.only('email', 'display_name').get(
        pk=login_id, subject_type='staff', is_active=True)
    name = ' '.join((user.display_name or '').split())
    if not user.email or not name or '@' in name or len(name) > 90:
        raise ValueError('Missing operator identity')
    cursor.execute("""SELECT a.id FROM public.support_accounts a
        JOIN public.support_account_team_access x ON x.account_id=a.id
        JOIN public.support_teams t ON t.id=x.team_id
        WHERE lower(trim(a.email))=lower(trim(%s)) AND a.account_scope='staff' AND a.is_active
          AND x.can_receive_tickets AND t.is_active AND t.key='ai_team' AND t.name=%s
        FOR SHARE OF a,x,t""", [user.email, TEAM])
    rows = cursor.fetchall()
    if len(rows) != 1:
        raise ValueError('Ai Team operator could not be matched uniquely')
    return rows[0][0], name


def case_details(asset, job, name):
    # Use a stable import reference rather than a meeting link or a free-text title.
    reference = str(asset.pk)
    session = str(asset.scope.get('session_number', ''))
    number = session if re.fullmatch(r'[0-9]{1,5}', session) else 'unknown'
    attempts = job.scope.get('attempt')
    count = attempts if type(attempts) is int and 0 <= attempts <= 99 else 'unknown'
    reason = GUIDANCE.get(job.scope.get('reason'), 'Review the recorded failure and privacy checks in the LMS video journal.')
    title = f'[LMS server] Video editing issue | Session {number} | {reference[:8]}'
    detail = (
        f'Automatic report from the LMS server. Recommended operator: {name}. '
        'Any authorised team member may resolve this ticket.\n'
        f'Lecture recording import: {reference}\nSession: {number}\n'
        f'Import time (UTC): {asset.created_at.strftime("%Y-%m-%d %H:%M")}\nAttempts: {count}\n'
        f'{reason}\nPlease check the editing rules and correct the underlying fault. '
        'Preserve the original. Resume through the approved worker and verify protected playback '
        'in the LMS and Quality before closing. Do not publish raw footage.'
    )
    return title, detail


def sync_ticket(asset, job, route):
    key = str(uuid.uuid5(CONTROL, str(asset.pk)))
    with transaction.atomic(using=PORTAL), connections[PORTAL].cursor() as cur:
        cur.execute("SET LOCAL lock_timeout='2s'")
        cur.execute("SET LOCAL statement_timeout='5s'")
        cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', [key])
        cur.execute("""SELECT public_id,metadata->>'source' FROM public.tickets
                       WHERE metadata->>'lms_ticket_id'=%s LIMIT 2""", [key])
        existing = cur.fetchall()
        if existing:
            if len(existing) != 1 or existing[0][1] != SOURCE or not existing[0][0]:
                raise ValueError('Ambiguous incident reference')
            return existing[0][0]  # Never reopen, reassign or rewrite a handled ticket.
        account_id, name = operator(route['login_id'], cur)
        if account_id != route['operator_id']:
            raise ValueError('Configured operator changed')
        title, detail = case_details(asset, job, name)
        cur.execute("SELECT nextval('public.tickets_id_seq')")
        pk = cur.fetchone()[0]
        public_id = f'KBC-{pk:06d}'
        data = json.dumps({'source': SOURCE, 'lms_ticket_id': key, 'ticket_public_id': public_id,
                           'assigned_team': TEAM, 'recommended_operator_id': account_id,
                           'technical_subcategory': 'AI Team', 'subject': title})
        cur.execute("""INSERT INTO public.tickets
            (id,public_id,category,technical_subcategory,subject,inquiry,status,priority,
             assigned_team,assigned_agent_id,metadata,ticket_type,queue_scope,workflow_stage,
             dashboard_bucket,can_show_conversation,can_receive_chat)
            VALUES (%s,%s,'Technical','AI Team',%s,%s,'Open','High',%s,%s,%s::jsonb,
                    'standard','ai_team','active','ai_team',FALSE,FALSE)""",
                    [pk, public_id, title, detail, TEAM, account_id, data])
        cur.execute("""INSERT INTO public.ticket_history
            (ticket_id,event_type,actor_type,actor_label,payload,created_at)
            VALUES (%s,'created','system','LMS server',%s::jsonb,NOW())""",
                    [pk, json.dumps({'source': SOURCE, 'assignedAgentId': account_id})])
        return public_id


def configure(login_id=None, *, since=None):
    route = {'enabled': False}
    if login_id is not None:
        if not since or since.tzinfo is None or since > timezone.now():
            raise ValueError('An explicit past cutoff is required')
        with transaction.atomic(using=PORTAL), connections[PORTAL].cursor() as cur:
            account_id, _ = operator(login_id, cur)
        route = {'enabled': True, 'login_id': login_id, 'operator_id': account_id, 'since': since.isoformat()}
    with transaction.atomic():
        entry, _ = Import.objects.select_for_update().get_or_create(pk=CONTROL, target_kind=CONTROL_KIND, defaults={
            'fingerprint': hashlib.sha256(CONTROL.bytes).hexdigest(), 'title': 'Lecture processing alerts',
            'status': JOURNAL_STATUS})
        entry.scope, entry.lease_until = route, None
        entry.save(update_fields=['scope', 'lease_until', 'updated_at'])


def _dispatch(job_id, route, now):
    with transaction.atomic():
        job = Import.objects.select_for_update().filter(pk=job_id, target_kind=JOB_KIND,
            status=JOURNAL_STATUS, scope__state='review_required').first()
        if not job or job.scope.get('montage_ticket') or (job.lease_until and job.lease_until > now):
            return False
        asset = Import.objects.select_for_update().filter(pk=job.target_id, target_kind='live_session',
            status__in=['queued', 'processing', 'uploading', 'failed']).first()
        if not asset or asset.component_id != job.component_id or binding(asset) != job.scope.get('binding'):
            return False
        if (asset.lease_until and asset.lease_until > now) or asset.scope.get('tutor_part_exclusion'):
            return False
        receipt = sync_ticket(asset, job, route)
        job.scope = {**job.scope, 'montage_ticket': receipt}
        job.save(update_fields=['scope', 'updated_at'])
        return True


def report_due(limit=10):
    if os.environ.get('TUTOR_VIDEO_DISPATCH_ENABLED', '').lower() != 'true':
        return 0
    now = timezone.now()
    with transaction.atomic():
        config = Import.objects.select_for_update().filter(pk=CONTROL, target_kind=CONTROL_KIND).first()
        if not config or config.scope.get('enabled') is not True or (config.lease_until and config.lease_until > now):
            return 0
        route = config.scope
        since = instant(route.get('since'))
        if not since:
            raise ValueError('Missing incident cutoff')
        candidates = Import.objects.filter(target_kind=JOB_KIND, status=JOURNAL_STATUS, created_at__gte=since,
            scope__state='review_required', scope__montage_ticket__isnull=True).filter(
            Q(lease_until__isnull=True) | Q(lease_until__lte=now)).order_by('pk')
        # Advance the monitor only. Never alter a worker lease or retry timestamp to rotate a page.
        position = route.get('position')
        if position:
            candidates = candidates.filter(pk__gt=position)
        size = max(1, min(limit, 25))
        page = list(candidates.values_list('pk', flat=True)[:size+1])
        config.lease_until = now + timedelta(minutes=5)
        config.scope = {**route, 'position': str(page[size-1]) if len(page) > size else ''}
        config.save(update_fields=['lease_until', 'scope'])
    completed = 0
    for job_id in page[:size]:
        try:
            if _dispatch(job_id, route, now):
                completed += 1
        except Exception as error:
            logger.warning('Montage ticket pending (%s). No media action taken.', type(error).__name__)
    return completed
