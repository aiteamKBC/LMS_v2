"""Owner-operated activation after the reviewed AWS release and smoke check."""
import hashlib
import re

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

    def handle(self, *args, **options):
        import json
        from curriculum_api.models import CurriculumVideoImport
        from curriculum_api.tutor_video_jobs import POLICY_ID, POLICY_KIND, JOURNAL_STATUS, MAX_RUNNING, configuration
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
        if reasons:
            if not options['enable'] or not previous_task or previous_task == config.get('task_definition'):
                raise CommandError('Review recovery requires enabling a different, verified fixed processor revision.')
            config['review_recovery'] = {'from_task_definition': previous_task,
                'to_task_definition': config['task_definition'], 'reasons': sorted(set(reasons)),
                'allow_legacy_encoder_completion': options.get('allow_legacy_encoder_completion') is True}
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
