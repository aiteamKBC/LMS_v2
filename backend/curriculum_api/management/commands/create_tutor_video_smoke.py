"""Create one isolated TEST import with no LMS component publication."""
import hashlib
import uuid

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Prepare a bounded real-source test; keeps all real occurrence/player links untouched.'

    def add_arguments(self, parser):
        parser.add_argument('--source-import-id', required=True)
        parser.add_argument('--start', type=float, default=1800)
        parser.add_argument('--duration', type=float, default=600)
        parser.add_argument('--task-definition', help='Reviewed revision of the existing processor family, for pre-activation testing.')

    def handle(self, *args, **options):
        from curriculum_api.models import CurriculumVideoImport
        from curriculum_api.tutor_video_jobs import configuration, _job, JOURNAL_STATUS
        from curriculum_api.tutor_video_policy import VERSION, binding
        config = configuration()
        if not config or not config.get('task_definition'):
            raise CommandError('Prepare the private processor task configuration first.')
        candidate = options.get('task_definition')
        if candidate:
            family, separator, revision = str(candidate).rpartition(':')
            if (not separator or not revision.isdigit()
                    or family != config['task_definition'].rsplit(':', 1)[0]):
                raise CommandError('The TEST processor must use the existing account, region and task family.')
            config = {**config, 'task_definition': candidate}
        if not (0 <= options['start'] <= 21600 and 1 <= options['duration'] <= 600):
            raise CommandError('Smoke tests are restricted to a sample of at most ten minutes.')
        original = CurriculumVideoImport.objects.get(pk=options['source_import_id'], target_kind='live_session')
        if not original.collection_id:
            raise CommandError('The source has no verified Bunny collection.')
        token = uuid.uuid4().hex
        fields = ('programme_id', 'programme_name', 'cohort_id', 'cohort_name', 'group_id', 'group_name',
                  'module_id', 'module_title', 'series_id', 'occurrence_id', 'graph_artifact_id',
                  'artifact_id', 'session_number', 'call_id', 'content_correlation_id')
        scope = {key: original.scope.get(key, '') for key in fields}
        scope.update(tutor_video_version=VERSION, tutor_video_smoke=True,
                     smoke_start_seconds=options['start'], smoke_duration_seconds=options['duration'])
        asset = CurriculumVideoImport.objects.create(id=uuid.uuid4(), target_kind='tutor_smoke',
            target_id=original.target_id, component_id=original.component_id,
            fingerprint=hashlib.sha256(('tutor-smoke:' + token).encode()).hexdigest(),
            source_url=original.source_at_start, source_at_start=original.source_at_start,
            library_id=original.library_id, collection_id=original.collection_id,
            title='TEST - Tutors automatic speaker selection and crop', scope=scope, status=JOURNAL_STATUS)
        asset.scope = {**asset.scope, 'tutor_video_binding': binding(asset)}
        asset.save(update_fields=['scope', 'updated_at'])
        job = _job(asset, config)
        # The operator launches this prepared task via the deployment account;
        # neither this command nor the ordinary worker publishes the TEST asset.
        job.scope = {**job.scope, 'state': 'launching', 'attempt': 1,
                     'client_token': hashlib.sha256(str(job.pk).encode()).hexdigest()}
        job.save(update_fields=['scope', 'updated_at'])
        self.stdout.write('TEST_IMPORT_ID=' + str(asset.pk))
        self.stdout.write('TEST_JOB_ID=' + str(job.pk))
