"""Owner-operated activation after the reviewed AWS release and smoke check."""
import hashlib
import re
import uuid

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone


class Command(BaseCommand):
    help = 'Configure tutors-only processing; never edits coaching transfers or meetings.'

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument('--enable', action='store_true')
        mode.add_argument('--pause', action='store_true')
        mode.add_argument('--prepare', action='store_true')
        mode.add_argument('--show', action='store_true')
        parser.add_argument('--region')
        parser.add_argument('--cluster')
        parser.add_argument('--task-definition')
        parser.add_argument('--subnet', action='append', default=[])
        parser.add_argument('--security-group', action='append', default=[])
        parser.add_argument('--max-running', type=int, default=1)
        parser.add_argument('--recover-review-reason', action='append', default=[],
            choices=['prepared_video_frame_metadata_changed', 'shared_content_not_confirmed'],
            help='Approve rechecking a held post-encode result only on this fixed processor revision.')
        parser.add_argument('--allow-legacy-encoder-completion', action='store_true',
            help='Accept reviewed older post-encode terminal results when ECS history has expired.')
        parser.add_argument('--recover-from-task-definition', default='',
            help='Exact older held revision, in the same ECS family, to recheck on the verified fixed release.')
        parser.add_argument('--recover-import-id', action='append', default=[],
            help='Limit a reviewed recovery to these exact held imports on that source revision.')

    def handle(self, *args, **options):
        import json
        from curriculum_api.models import CurriculumVideoImport
        from curriculum_api.tutor_video_jobs import POLICY_ID, POLICY_KIND, JOB_KIND, JOURNAL_STATUS, MAX_RUNNING, configuration
        config = configuration() or {}
        previous_task = config.get('task_definition')
        if options['show']:
            self.stdout.write(json.dumps(config, sort_keys=True))
            return
        # Report the actual target before mutation, never a connection string.
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute('SELECT current_database()')
                database = cursor.fetchone()[0]
        else:
            database = 'isolated-sqlite'
        self.stdout.write(f'Tutor policy target: {connection.vendor}/{database}; Tutors only.')
        if options['region']:
            region = options['region']
            cluster = options['cluster'] or ''
            task = options['task_definition'] or ''
            pattern = rf'arn:aws:ecs:{re.escape(region)}:(\d{{12}}):task-definition/[\w-]+:\d+'
            matched = re.fullmatch(pattern, task)
            if not matched or not cluster or not options['subnet'] or not options['security_group']:
                raise CommandError('A region, versioned ECS task, cluster and private network are required.')
            if any(not re.fullmatch(r'subnet-[a-f0-9]+', v) for v in options['subnet']):
                raise CommandError('Invalid private subnet identifier.')
            if any(not re.fullmatch(r'sg-[a-f0-9]+', v) for v in options['security_group']):
                raise CommandError('Invalid security group identifier.')
            if not 1 <= options['max_running'] <= MAX_RUNNING:
                raise CommandError(f'The processing concurrency must be between one and {MAX_RUNNING}.')
            config.update(region=region, cluster=cluster, task_definition=task,
                max_running=options['max_running'], network={'awsvpcConfiguration': {
                    'subnets': options['subnet'], 'securityGroups': options['security_group'],
                    'assignPublicIp': 'DISABLED'}})
            if task != previous_task:
                config.pop('review_recovery', None)
        reasons = options.get('recover_review_reason') or []
        explicit_source = options.get('recover_from_task_definition') or ''
        requested = options.get('recover_import_id') or []
        if requested and not reasons:
            raise CommandError('A scoped retry requires an explicit review reason.')
        if reasons:
            source_task = explicit_source or previous_task
            target_task = config.get('task_definition') or ''
            if not options['enable'] or not source_task or source_task == target_task:
                raise CommandError('Review recovery requires enabling a different, verified fixed processor revision.')
            if explicit_source:
                pattern = r'arn:aws:ecs:[a-z0-9-]+:\d{12}:task-definition/[\w-]+:[1-9]\d*'
                if (not re.fullmatch(pattern, source_task) or not re.fullmatch(pattern, target_task)
                        or source_task.rsplit(':', 1)[0] != target_task.rsplit(':', 1)[0]):
                    raise CommandError('The historical source must be an exact revision in the fixed task family.')
                if not CurriculumVideoImport.objects.filter(target_kind=JOB_KIND, status=JOURNAL_STATUS,
                        scope__state='review_required', scope__task_definition=source_task,
                        scope__reason__in=reasons).exists():
                    raise CommandError('No held post-encode result matches that source revision and reason.')
            config['review_recovery'] = {'from_task_definition': source_task,
                'to_task_definition': config['task_definition'], 'reasons': sorted(set(reasons)),
                'allow_legacy_encoder_completion': options.get('allow_legacy_encoder_completion') is True}
            if requested:
                from curriculum_api.tutor_video_policy import binding
                try:
                    ids = {str(uuid.UUID(str(value))) for value in requested}
                except ValueError:
                    raise CommandError('Use exact recording import IDs.') from None
                parents = CurriculumVideoImport.objects.filter(pk__in=ids, target_kind='live_session',
                    status__in=['queued', 'failed', 'processing', 'uploading'])
                expected = {str(row.pk): binding(row) for row in parents}
                held = list(CurriculumVideoImport.objects.filter(target_kind=JOB_KIND,
                    target_id__in=ids, status=JOURNAL_STATUS, scope__state='review_required',
                    scope__task_definition=source_task, scope__reason__in=reasons
                    ).values_list('target_id', 'scope__binding'))
                if set(expected) != ids or len(held) != len(ids) or dict(held) != expected:
                    raise CommandError('Selected recordings must match current held jobs on the source revision.')
                config['review_recovery']['imports'] = expected
        elif explicit_source:
            raise CommandError('A historical source requires an explicit post-encode reason and fixed revision.')
        elif options.get('allow_legacy_encoder_completion'):
            raise CommandError('Legacy completion needs an explicit post-encode reason and fixed revision.')
        if options['enable']:
            if not all(config.get(k) for k in ('region', 'cluster', 'task_definition', 'network')):
                raise CommandError('Prepare and smoke-test the versioned processor task before activation.')
            config['enabled'] = True
            config['activated_at'] = config.get('activated_at') or timezone.now().isoformat()
        else:
            config['enabled'] = False
        with transaction.atomic():
            CurriculumVideoImport.objects.update_or_create(pk=POLICY_ID, defaults={
                'target_kind': POLICY_KIND, 'target_id': '', 'component_id': '',
                'fingerprint': hashlib.sha256(b'lms:tutor-video-policy:v1').hexdigest(),
                'title': 'Tutors-only video processing policy', 'library_id': '',
                'status': JOURNAL_STATUS, 'scope': config})
        saved = configuration()
        if saved != config:
            raise CommandError('The saved tutor video policy could not be verified.')
        self.stdout.write('Tutors-only video processing ' + ('enabled.' if saved['enabled'] else 'prepared/paused.'))
