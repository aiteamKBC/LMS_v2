"""The rollback button: planning, pause and release history, without GitHub or AWS."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import rollback_release as rb

CI = Path(__file__).resolve().parent
WORKFLOWS = CI.parent / 'workflows'


def digest(letter):
    return 'sha256:' + letter * 64


class FakeAWS:
    """An S3 bucket and an image registry held in memory."""

    def __init__(self):
        self.objects, self.images, self.tags, self.writes, self.broken = {}, set(), {}, [], ()

    def __call__(self, *args, data=None):
        command = ' '.join(args[:2])
        if command in self.broken:
            raise rb.RollbackError(command + ' failed')
        if command == 's3api list-objects-v2':
            prefix = args[args.index('--prefix') + 1]
            return json.dumps([k for k in self.objects if k.startswith(prefix)] or None).encode()
        if command == 's3 cp' and args[2] == '-':
            key = args[3].split('/', 3)[3]
            self.objects[key] = data
            self.writes.append(key)
            return b''
        if command == 's3 cp':
            return self.objects[args[2].split('/', 3)[3]]
        if command == 'ecr describe-images':
            kind, value = args[args.index('--image-ids') + 1].split('=')
            value = self.tags.get(value) if kind == 'imageTag' else value
            if value not in self.images:
                raise rb.RollbackError('ImageNotFoundException')
            return json.dumps({'imageDigest': value,
                               'imageTags': [t for t, d in self.tags.items() if d == value]}).encode()
        raise AssertionError('Unexpected AWS call: ' + ' '.join(args))

    def release(self, day, letter, page=None):
        page = page or ('page-' + letter).encode()
        release_id = f'202612{day:02d}T100000Z-' + letter * 40
        self.objects[rb.GOOD + release_id + '/index.html'] = page
        self.objects[rb.GOOD + release_id + '/release.json'] = json.dumps({
            'commit': letter * 40, 'digest': digest(letter),
            'index_sha256': hashlib.sha256(page).hexdigest()}).encode()
        self.images.add(digest(letter))
        return release_id

    def go_live(self, letter):
        self.images.add(digest(letter))
        self.tags.update({'staging': digest(letter), 'last-good': digest(letter)})
        self.objects['index.html'] = ('page-' + letter).encode()

    def state(self):
        return json.loads(self.objects.get(rb.STATE_KEY, b'{}'))


class RollbackCase(unittest.TestCase):
    def setUp(self):
        self.aws = FakeAWS()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / 'output'
        env = {'BUCKET': 'site', 'ECR_REPOSITORY': 'repo', 'IMAGE_TAG': 'staging', 'GITHUB_OUTPUT': str(self.output),
               'GITHUB_STEP_SUMMARY': str(self.root / 'summary'), 'ACTION': 'rollback', 'CONFIRM': 'ROLLBACK',
               'REASON': 'broken page', 'VERSION': '', 'DATABASE_CHECKED': 'false', 'BACKEND': 'true',
               'FRONTEND': 'true'}
        self.migrations = patch.object(rb, 'migrations_between', return_value=[]).start()
        self.approval = patch.object(rb, 'approval_required', return_value=True).start()
        patch.object(rb, 'aws', self.aws).start()
        patch.object(rb, 'LOCAL', self.root / 'state').start()
        patch.dict(os.environ, env).start()
        patch('builtins.print').start()
        self.addCleanup(patch.stopall)
        self.a = self.aws.release(1, 'a')
        self.b = self.aws.release(2, 'b')
        self.c = self.aws.release(3, 'c')
        self.aws.go_live('c')

    def plan(self, **env):
        self.output.unlink(missing_ok=True)
        with patch.dict(os.environ, env):
            rb.plan()
        return dict(line.split('=', 1) for line in self.output.read_text().splitlines())

    def prepare(self, planned):
        with patch.dict(os.environ, TARGET=planned['target'], LIVE_DIGEST=planned['live_digest'],
                        LIVE_INDEX=planned['live_index']):
            rb.prepare()


class PlanTests(RollbackCase):
    def test_empty_version_is_the_one_before_live(self):
        self.assertEqual(self.plan()['target'], self.b)

    def test_chosen_version_and_missing_images(self):
        self.assertEqual(self.plan(VERSION='aaaaaaa')['target'], self.a)
        self.aws.images.discard(digest('b'))
        self.assertEqual(self.plan()['target'], self.a)
        with self.assertRaisesRegex(rb.RollbackError, 'no longer exists'):
            self.plan(VERSION='bbbbbbb')

    def test_unproven_or_malformed_version_is_refused(self):
        for version in ('ddddddd', 'aaa', 'main', '$(id)'):
            with self.subTest(version=version), self.assertRaises(rb.RollbackError):
                self.plan(VERSION=version)

    def test_unrecorded_live_version_goes_to_the_newest_proven_one(self):
        self.aws.go_live('d')
        self.assertEqual(self.plan()['target'], self.c)

    def test_no_earlier_version(self):
        self.aws.go_live('a')
        with self.assertRaisesRegex(rb.RollbackError, 'No earlier'):
            self.plan()
        with patch.dict(os.environ, ACTION='preview'):
            rb.plan()       # a preview explains instead of failing
        self.assertFalse(self.output.exists())

    def test_rollback_needs_confirmation_reason_and_approval(self):
        for env in ({'CONFIRM': 'yes'}, {'REASON': ' '}):
            with self.subTest(env=env), self.assertRaises(rb.RollbackError):
                self.plan(**env)
        self.approval.return_value = False
        for action in ('rollback', 'resume deploys'):
            with self.subTest(action=action), self.assertRaisesRegex(rb.RollbackError, 'Approval is not set up'):
                self.plan(ACTION=action)
        self.plan(ACTION='preview', CONFIRM='', REASON='')

    def test_migrations_need_an_explicit_check(self):
        self.migrations.return_value = ['backend/x/migrations/0002_y.py']
        with self.assertRaisesRegex(rb.RollbackError, 'Migrations differ'):
            self.plan()
        self.assertEqual(self.plan(DATABASE_CHECKED='true')['target'], self.b)
        self.plan(ACTION='preview')
        self.migrations.assert_called_with('b' * 40, 'c' * 40)

    def test_planning_never_writes(self):
        self.plan()
        self.plan(ACTION='preview')
        self.assertEqual(self.aws.writes, [])


class RollbackTests(RollbackCase):
    def test_prepare_pauses_deploys_and_stages_the_exact_release(self):
        self.prepare(self.plan())
        self.assertEqual((self.root / 'state/target-digest').read_text().strip(), digest('b'))
        self.assertEqual((self.root / 'state/target-index.html').read_bytes(), b'page-b')
        with self.assertRaisesRegex(rb.RollbackError, 'paused'):
            rb.guard()

    def test_changed_live_version_or_damaged_page_changes_nothing(self):
        planned = self.plan()
        self.aws.go_live('d')
        with self.assertRaisesRegex(rb.RollbackError, 'live version changed'):
            self.prepare(planned)
        self.aws.go_live('c')
        self.aws.objects[rb.GOOD + self.b + '/index.html'] = b'other'
        with self.assertRaisesRegex(rb.RollbackError, 'does not match'):
            self.prepare(planned)
        self.assertEqual(self.aws.writes, [])

    def test_unfinished_rollback_continues_to_the_same_target(self):
        self.prepare(self.plan(VERSION='aaaaaaa'))
        self.aws.tags['staging'] = digest('a')      # image moved, page not yet
        self.assertEqual(self.plan()['target'], self.a)

    def test_version_already_rolled_back_from_is_not_offered_again(self):
        self.prepare(self.plan())
        self.aws.go_live('b')
        rb.resume()
        self.aws.release(4, 'd')
        self.aws.go_live('d')
        self.assertEqual(self.plan()['target'], self.b)
        self.assertEqual(self.plan(VERSION='ccccccc')['target'], self.c)

    def test_first_deploy_after_resume_must_ship_everything(self):
        self.prepare(self.plan())
        self.aws.go_live('b')
        rb.resume()
        with patch.dict(os.environ, FRONTEND='false'), self.assertRaisesRegex(rb.RollbackError, 'backend and the front'):
            rb.guard()
        rb.guard()
        self.aws.go_live('d')
        rb.record_deploy('d' * 40)
        with patch.dict(os.environ, FRONTEND='false'):
            rb.guard()

    def test_unreadable_pause_blocks_deploys(self):
        for broken in ('s3api list-objects-v2', 's3 cp'):
            self.aws.objects[rb.STATE_KEY] = b'{"paused": false}'
            self.aws.broken = (broken,)
            with self.subTest(broken=broken), self.assertRaises(rb.RollbackError):
                rb.guard()
        self.aws.broken = ()
        self.aws.objects[rb.STATE_KEY] = b'not json'
        with self.assertRaisesRegex(rb.RollbackError, 'unreadable'):
            rb.guard()
        del self.aws.objects[rb.STATE_KEY]
        rb.guard()


class RecordTests(RollbackCase):
    def test_only_a_last_good_image_is_recorded(self):
        self.aws.go_live('d')
        self.aws.tags['last-good'] = digest('c')
        with self.assertRaisesRegex(rb.RollbackError, 'not the last-good'):
            rb.record('d' * 40)
        self.assertEqual(self.aws.writes, [])
        self.aws.tags['last-good'] = digest('d')
        rb.record('d' * 40)
        self.assertEqual(rb.releases()[0]['commit'], 'd' * 40)

    def test_bootstrap_records_the_live_build_once(self):
        self.aws.objects = {'index.html': b'page-c'}
        self.aws.tags.update({'e' * 40: digest('c'), 'candidate-' + 'c' * 40 + '-12-1': digest('c')})
        rb.bootstrap()
        rb.bootstrap()
        self.assertEqual([item['commit'] for item in rb.releases()], ['c' * 40])


class MigrationTests(unittest.TestCase):
    def test_only_migration_files_are_reported(self):
        names = ['backend/a/migrations/0002_x.py', 'backend/a/migrations/__init__.py', 'backend/a/views.py']
        with patch.object(rb.subprocess, 'run') as run:
            run.return_value = subprocess.CompletedProcess([], 0, '\n'.join(names), '')
            self.assertEqual(rb.migrations_between('a' * 40, 'b' * 40), names[:1])
            run.return_value = subprocess.CompletedProcess([], 128, '', '')
            with self.assertRaises(rb.RollbackError):
                rb.migrations_between('a' * 40, 'b' * 40)


class SwitchReleaseTests(unittest.TestCase):
    """The real deploy.sh against a fake AWS command."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'bin').mkdir()
        (self.root / '.github/ci').mkdir(parents=True)
        (self.root / '.deploy-state').mkdir()
        shutil.copyfile(CI / 'deploy.sh', self.root / '.github/ci/deploy.sh')
        fake = self.root / 'bin/aws'
        fake.write_text('''#!/usr/bin/env bash
echo "aws $*" >> "$EVENTS"
case "$1 $2" in
  'ecr batch-get-image') echo "${MANIFEST:-STORED}";;
  'ecs list-services') echo day-api;;
  'ecs wait') exit "${WAIT_FAIL:-0}";;
esac
''')
        fake.chmod(0o700)

    def run_switch(self, **env):
        full = dict(os.environ, PATH=str(self.root / 'bin') + os.pathsep + os.environ['PATH'],
                    EVENTS=str(self.root / 'events'), ECR_REPOSITORY='repo', IMAGE_TAG='staging', ECS_CLUSTER='c',
                    BUCKET='site', DISTRIBUTION='dist', **env)
        result = subprocess.run(['bash', '.github/ci/deploy.sh', 'switch-release'], cwd=self.root, env=full,
                                capture_output=True, text=True, timeout=20)
        events = self.root / 'events'
        return result.returncode, events.read_text() if events.exists() else ''

    def stage(self):
        (self.root / '.deploy-state/target-digest').write_text(digest('b') + '\n')
        (self.root / '.deploy-state/target-index.html').write_text('page')

    def test_backend_is_healthy_before_the_page_changes(self):
        self.stage()
        code, events = self.run_switch()
        self.assertEqual(code, 0, events)
        order = ['imageDigest=' + digest('b'), 'put-image', 'update-service', 'ecs wait', 'index.html',
                 'create-invalidation']
        positions = [events.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        self.assertIn('--image-tag staging --image-manifest STORED', events)

    def test_failures_stop_early(self):
        self.assertEqual(self.run_switch()[1], '')          # nothing prepared
        self.stage()
        code, events = self.run_switch(MANIFEST='None')
        self.assertNotEqual(code, 0)
        self.assertNotIn('put-image', events)
        code, events = self.run_switch(WAIT_FAIL='1')
        self.assertNotEqual(code, 0)
        self.assertNotIn('s3://site/index.html', events)


class WorkflowTests(unittest.TestCase):
    def test_deploys_honour_the_pause_and_record_only_proven_releases(self):
        workflow = (WORKFLOWS / 'deploy-aws.yml').read_text()
        order = ['rollback_release.py guard', 'rollback_release.py bootstrap', 'deploy.sh push-candidate',
                 'deploy.sh mark-good', 'rollback_release.py record', 'deploy.sh rollback']
        positions = [workflow.index(item) for item in order]
        self.assertEqual(positions, sorted(positions))
        for step in ('bootstrap', 'record'):
            before = workflow.split('rollback_release.py ' + step)[0].rsplit('- name:', 1)[1]
            self.assertIn('continue-on-error: true', before)
        guard = workflow.split('rollback_release.py guard')[0].rsplit('- name:', 1)[1]
        self.assertNotIn('continue-on-error', guard)

    def test_every_change_waits_for_approval_and_the_deploy_lock(self):
        workflow = (WORKFLOWS / 'rollback-production.yml').read_text()
        self.assertIn("if: github.ref == 'refs/heads/main'", workflow)
        self.assertIn('environment: ' + rb.APPROVAL_ENVIRONMENT, workflow)
        for job in ('  rollback:\n', '  resume:\n'):
            body = workflow.split(job, 1)[1]
            self.assertIn('needs: [plan, approve]', body[:200])
            self.assertIn('group: deploy-aws', body)
        # User text reaches scripts only through the environment
        for line in workflow.splitlines():
            if 'run:' in line or line.startswith('          '):
                if '${{ inputs.' in line:
                    self.assertRegex(line, r'^\s+[A-Z_]+: \$\{\{ inputs\.\w+ \}\}$')


if __name__ == '__main__':
    unittest.main()
