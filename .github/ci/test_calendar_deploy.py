"""Exercise the real deployment shell against fake Docker/AWS commands."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import json
import re
import tempfile
import unittest

CI = Path(__file__).resolve().parent
ROOT = CI.parent.parent
COMMIT = 'a' * 40
DIGEST = 'sha256:' + 'b' * 64


class DeployOrderingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        (self.root / '.github/ci').mkdir(parents=True)
        (self.root / '.github/ci/deploy.sh').write_text((CI / 'deploy.sh').read_text(), encoding='utf-8', newline='\n')
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ['PATH'],
                        EVENTS=str(self.root / 'events').replace('\\', '/'), COMMIT=COMMIT,
                        REGISTRY='registry', ECR_REPOSITORY='repository', IMAGE_TAG='live',
                        ECS_CLUSTER='cluster', GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='1',
                        PYTHON='fake-python', BUCKET='static-bucket', DISTRIBUTION='distribution')
        git_bash = Path('C:/Program Files/Git/bin/bash.exe')
        self.bash = str(git_bash) if os.name == 'nt' and git_bash.exists() else shutil.which('bash')
        if not self.bash:
            self.fail('Bash is required to verify deployment guards')
        mock_bin = self.bin.as_posix()
        if os.name == 'nt':
            mock_bin = '/' + mock_bin[0].lower() + mock_bin[2:]
        self.env['MOCK_BIN'] = mock_bin
        self.command('fake-python', '''
echo "python $2" >> "$EVENTS"
if [ "$2" = verified-digest ]; then
  [ "${GATE_FAIL:-0}" = 0 ] || exit 1
  echo "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
fi
''')
        self.command('gunzip', 'echo image')
        self.command('docker', '''
echo "docker $*" >> "$EVENTS"
[ "$1" != load ] || cat >/dev/null
''')
        self.command('aws', '''
echo "aws $*" >> "$EVENTS"
case "$1 $2" in
  'ecr batch-get-image')
    case "$*" in
      *imageDigest=*) echo CANDIDATE;;
      *imageTag=last-good*)
        if [ -f .mock-last-good ]; then cat .mock-last-good
        elif [ "${STALE_LAST_GOOD:-0}" = 0 ]; then echo PREVIOUS; else echo STALE; fi;;
      *) if [ -f .mock-live ]; then cat .mock-live; else echo PREVIOUS; fi;; esac;;
  'ecr put-image')
    tag=''; manifest=''
    while [ "$#" -gt 0 ]; do
      case "$1" in --image-tag) tag=$2; shift 2;; --image-manifest) manifest=$2; shift 2;; *) shift;; esac
    done
    if [ "$tag" = "$COMMIT" ]; then
      case "${COMMIT_TAG:-new}" in
        immutable) echo "An error occurred (ImageTagAlreadyExistsException) when calling the PutImage operation: The image tag '$COMMIT' already exists"; exit 254;;
        same) echo 'An error occurred (ImageAlreadyExistsException) when calling the PutImage operation'; exit 254;;
        broken) echo 'An error occurred (AccessDeniedException) when calling the PutImage operation'; exit 254;;
      esac
    fi
    if [ "$tag" = live ]; then
      [ ! -f .deploy-state/pushed ] || echo 'promotion-intent-present' >> "$EVENTS"
      echo "$manifest" > .mock-live
      if [ "${FAIL_PROMOTE:-0}" = 1 ]; then echo 'Ambiguous network failure'; exit 1; fi
    elif [ "$tag" = last-good ]; then
      echo "$manifest" > .mock-last-good
      if [ "${FAIL_MARK_GOOD:-0}" = 1 ]; then echo 'Ambiguous mark-good response'; exit 1; fi
    fi;;
  'ecs list-services') printf 'curriculum-api\\nsession-worker\\n';;
  'ecs update-service') [ "${FAIL_RESTART:-0}" = 0 ] || exit 1;;
  'ecs wait'|'ecs describe-services')
    [ "$2" != wait ] || [ "${FAIL_WAIT:-0}" = 0 ] || exit 1
    count=0
    in_services=0
    for arg in "$@"; do
      if [ "$arg" = --services ]; then in_services=1; continue; fi
      if [ "$in_services" = 1 ]; then
        case "$arg" in --*) break;; *) count=$((count + 1));; esac
      fi
    done
    [ "$count" -le 10 ] || { echo 'Too many services' >&2; exit 1; }
    case "$*" in *"rolloutState=='FAILED'"*)
      [ "${FAIL_LAST_BATCH:-0}" != 1 ] || case "$*" in *service-11*) echo service-11;; esac;;
    esac;;
  's3 sync'|'s3 cp')
    if [ "$3" = s3://static-bucket ]; then
      [ "${FAIL_BACKUP:-0}" = 0 ] || exit 1
      mkdir -p "$4/assets"
      [ "${MISSING_BACKUP_INDEX:-0}" = 0 ] && echo old-page > "$4/index.html"
      echo old-public > "$4/logo.svg"
      echo old-js > "$4/assets/old.js"
    elif [ "$3" = out ]; then
      [ -f .deploy-state/frontend ] || exit 92
      echo frontend-intent-present >> "$EVENTS"
      mkdir -p .mock-remote/assets
      case "$*" in
        *'--include '*.html*) cp "$3/index.html" .mock-remote/index.html; [ "${FAIL_HTML:-0}" = 0 ] || exit 1;;
        *) cp "$3/logo.svg" .mock-remote/logo.svg; cp "$3/assets/new.js" .mock-remote/assets/new.js; [ "${FAIL_ASSETS:-0}" = 0 ] || exit 1;; esac
    else
      [ "${FAIL_RESTORE:-0}" = 0 ] || exit 1
      [ -s "$3/logo.svg" ] || exit 93
      # Model S3 sync's same-size/newer-remote skip; recursive cp forces bytes.
      if [ "$2" = sync ] && [ "${NEWER_REMOTE_SAME_SIZE:-0}" = 1 ]; then exit 0; fi
      if [ "$2" = cp ]; then case "$*" in *'--recursive'*) :;; *) exit 94;; esac; fi
      mkdir -p .mock-remote/assets
      case "$*" in
        *'--include '*.html*) cp "$3/index.html" .mock-remote/index.html;;
        *) cp "$3/logo.svg" .mock-remote/logo.svg; cp "$3/assets/old.js" .mock-remote/assets/old.js;; esac
    fi;;
  'cloudfront create-invalidation') [ "${FAIL_INVALIDATION:-0}" = 0 ] || exit 1; echo synthetic-invalidation;;
esac
''')

    def command(self, name, script):
        path = self.bin / name
        path.write_text('#!/usr/bin/env bash\nset -eu\n' + script, encoding='utf-8', newline='\n')
        path.chmod(0o700)

    def run_step(self, step, **env):
        return subprocess.run([self.bash, '-c', 'export PATH="$MOCK_BIN:$PATH"; exec bash .github/ci/deploy.sh "$1"',
                               'calendar-guard-test', step], cwd=self.root,
                              env=dict(self.env, **env), capture_output=True, text=True, timeout=15)

    def events(self):
        path = self.root / 'events'
        return path.read_text() if path.exists() else ''

    def smoke_result(self, probe_fail):
        self.command('curl', '''
case "$*" in *coach_api*) printf 401;; *) printf 200;; esac
''')
        self.command('health-python', '''
echo "probe $*" >> "$EVENTS"
exit "${PROBE_FAIL:-0}"
''')
        return self.run_step('smoke', SITE_URL='https://example.invalid',
                             PYTHON='health-python', PROBE_FAIL=str(probe_fail))

    def test_successful_smoke_requires_the_backend_readiness_probe(self):
        result = self.smoke_result(0)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('probe .github/ci/backend_health_smoke.py https://example.invalid',
                      (self.root / 'events').read_text())

    def test_failed_readiness_probe_fails_smoke_even_when_pages_return_200(self):
        result = self.smoke_result(1)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('/learner/home -> 200', result.stdout)
        self.assertIn('/coach_api/qms/deep-dive/records/summary/ -> 401', result.stdout)

    def test_candidate_push_never_changes_live_or_canonical_commit_tags(self):
        result = self.run_step('push-candidate')
        self.assertEqual(result.returncode, 0, result.stderr)
        events = self.events()
        self.assertIn('docker push -q registry/repository:candidate-' + COMMIT + '-123-1', events)
        self.assertIn('python record', events)
        self.assertNotIn('registry/repository:live', events)
        self.assertNotIn('docker push -q registry/repository:' + COMMIT, events)
        self.assertNotIn('put-image', events)
        self.assertFalse((self.root / '.deploy-state/pushed').exists())

    def test_unverified_candidate_cannot_mutate_ecr_or_restart_services(self):
        result = self.run_step('promote', GATE_FAIL='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('aws ', self.events())
        self.assertFalse((self.root / '.deploy-state/pushed').exists())

    def test_promote_uses_verified_digest_and_records_intent_before_live_write(self):
        result = self.run_step('promote')
        self.assertEqual(result.returncode, 0, result.stderr)
        events = self.events()
        self.assertLess(events.index('python verified-digest'), events.index('aws ecr batch-get-image'))
        self.assertIn('imageDigest=' + DIGEST, events)
        self.assertIn('--image-tag live --image-manifest CANDIDATE', events)
        self.assertIn('promotion-intent-present', events)
        self.assertNotIn('ecs update-service', events)

    def assert_existing_commit_tag_promotes(self, state):
        result = self.run_step('promote', COMMIT_TAG=state)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('--image-tag live --image-manifest CANDIDATE', self.events())
        self.assertEqual('already names an earlier build' in result.stdout, state == 'immutable')

    def test_existing_immutable_commit_tag_does_not_block_promotion(self):
        self.assert_existing_commit_tag_promotes('immutable')

    def test_existing_identical_commit_tag_does_not_block_promotion(self):
        self.assert_existing_commit_tag_promotes('same')

    def test_commit_tag_error_stops_before_live_write(self):
        result = self.run_step('promote', COMMIT_TAG='broken')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('AccessDeniedException', result.stderr)
        self.assertNotIn('--image-tag live', self.events())
        self.assertFalse((self.root / '.deploy-state/pushed').exists())

    def test_ambiguous_live_write_failure_retains_rollback_marker(self):
        result = self.run_step('promote', FAIL_PROMOTE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.root / '.deploy-state/pushed').exists())
        self.assertIn('promotion-intent-present', self.events())

    def test_ambiguous_mark_good_uses_captured_previous_image_not_mutated_tag(self):
        self.assertEqual(self.run_step('promote').returncode, 0)
        captured = self.root / '.deploy-state/previous-image-manifest.json'
        self.assertEqual(captured.read_text().strip(), 'PREVIOUS')
        result = self.run_step('mark-good', FAIL_MARK_GOOD='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / '.mock-last-good').read_text().strip(), 'CANDIDATE')
        before = len(self.events())
        result = self.run_step('rollback')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / '.mock-live').read_text().strip(), 'PREVIOUS')
        self.assertEqual(captured.read_text().strip(), 'PREVIOUS')
        self.assertNotIn('ecr batch-get-image', self.events()[before:])
        self.assertIn('--service session-worker', self.events()[before:])

    def test_repeated_promotion_cannot_overwrite_previous_manifest(self):
        self.assertEqual(self.run_step('promote').returncode, 0)
        result = self.run_step('promote')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / '.deploy-state/previous-image-manifest.json').read_text().strip(), 'PREVIOUS')

    def test_missing_previous_manifest_never_falls_back_to_a_mutable_tag(self):
        (self.root / '.deploy-state').mkdir()
        (self.root / '.deploy-state/pushed').write_text('pushed')
        result = self.run_step('rollback')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Captured previous image missing', result.stdout)
        self.assertEqual(self.events(), '')

    def test_pre_promotion_failure_rollback_never_changes_live_services(self):
        result = self.run_step('rollback')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.events(), '')

    def test_roll_without_promotion_is_blocked(self):
        result = self.run_step('roll')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.events(), '')

    def prepare_frontend(self):
        (self.root / 'out/assets').mkdir(parents=True)
        (self.root / 'out/index.html').write_text('new-page')
        (self.root / 'out/logo.svg').write_text('new-public')
        (self.root / 'out/assets/new.js').write_text('new-js')

    def test_failed_backup_stops_before_any_frontend_mutation(self):
        self.prepare_frontend()
        for failure in ({'FAIL_BACKUP': '1'}, {'MISSING_BACKUP_INDEX': '1'}):
            with self.subTest(failure=failure):
                result = self.run_step('frontend', **failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((self.root / '.deploy-state/frontend').exists())
                self.assertNotIn('aws s3 sync out ', self.events())

    def test_partial_asset_and_html_uploads_keep_rollback_intent(self):
        self.prepare_frontend()
        for failure in ('FAIL_ASSETS', 'FAIL_HTML'):
            with self.subTest(failure=failure):
                result = self.run_step('frontend', **{failure: '1'})
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertTrue((self.root / '.deploy-state/frontend').exists())
                self.assertIn('frontend-intent-present', self.events())
                result = self.run_step('rollback')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Complete frontend release restored', result.stdout)
        events = self.events()
        self.assertIn('previous-frontend s3://static-bucket', events)
        self.assertNotIn('--delete', events)
        self.assertTrue((self.root / '.deploy-state/previous-frontend/logo.svg').exists())

    def test_rollback_forces_same_size_newer_remote_assets_and_html(self):
        self.prepare_frontend()
        self.assertEqual(self.run_step('frontend').returncode, 0)
        for name, contents in (('logo.svg', b'new-public\n'), ('index.html', b'new-page\n')):
            remote = self.root / '.mock-remote' / name
            remote.write_bytes(contents)
            saved = self.root / '.deploy-state/previous-frontend' / name
            self.assertEqual(remote.stat().st_size, saved.stat().st_size)
            newer = saved.stat().st_mtime + 3600
            os.utime(remote, (newer, newer))
            self.assertGreater(remote.stat().st_mtime, saved.stat().st_mtime)
        before = len(self.events())
        result = self.run_step('rollback', NEWER_REMOTE_SAME_SIZE='1')
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ('logo.svg', 'index.html'):
            self.assertEqual((self.root / '.mock-remote' / name).read_bytes(),
                             (self.root / '.deploy-state/previous-frontend' / name).read_bytes())
        recovery = self.events()[before:]
        self.assertEqual(recovery.count('aws s3 cp '), 2)
        self.assertNotIn('aws s3 sync ', recovery)
        self.assertNotIn('--delete', recovery)
        self.assertLess(recovery.index('--exclude *.html'), recovery.index('--include *.html'))
        self.assertTrue((self.root / '.mock-remote/assets/new.js').exists())

    def test_backend_rollback_failure_still_attempts_frontend_recovery(self):
        self.prepare_frontend()
        self.assertEqual(self.run_step('frontend').returncode, 0)
        (self.root / '.deploy-state/pushed').write_text('pushed')
        (self.root / '.deploy-state/previous-image-manifest.json').write_text('PREVIOUS')
        result = self.run_step('rollback', FAIL_RESTART='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Complete frontend release restored', result.stdout)
        self.assertIn('--service session-worker', self.events())

    def test_different_live_and_last_good_images_block_promotion(self):
        result = self.run_step('promote', STALE_LAST_GOOD='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('differs from last-good', result.stderr)
        self.assertNotIn('ecr put-image', self.events())
        self.assertFalse((self.root / '.deploy-state/pushed').exists())

    def test_failed_worker_stability_still_restores_frontend_and_fails(self):
        self.prepare_frontend()
        self.assertEqual(self.run_step('frontend').returncode, 0)
        (self.root / '.deploy-state/pushed').write_text('pushed')
        (self.root / '.deploy-state/previous-image-manifest.json').write_text('PREVIOUS')
        result = self.run_step('rollback', FAIL_WAIT='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Complete frontend release restored', result.stdout)
        self.assertNotIn('Backend and service workers rolled back', result.stdout)

    def test_failed_cdn_invalidation_cannot_report_recovery_success(self):
        self.prepare_frontend()
        self.assertEqual(self.run_step('frontend').returncode, 0)
        result = self.run_step('rollback', FAIL_INVALIDATION='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('Complete frontend release restored', result.stdout)

    def test_failed_frontend_restore_is_reported_not_success(self):
        self.prepare_frontend()
        self.assertEqual(self.run_step('frontend').returncode, 0)
        result = self.run_step('rollback', FAIL_RESTORE='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Frontend rollback incomplete', result.stdout)
        self.assertNotIn('Complete frontend release restored', result.stdout)

    def test_wait_and_rollback_batch_all_ecs_requests(self):
        state = self.root / '.deploy-state'
        state.mkdir()
        (state / 'services').write_text(''.join(f'service-{i:02d}\n' for i in range(1, 12)))
        for step in ('wait', 'rollback'):
            if step == 'rollback':
                (state / 'pushed').write_text('pushed')
                (state / 'previous-image-manifest.json').write_text('PREVIOUS')
            result = self.run_step(step)
            self.assertEqual(result.returncode, 0, result.stderr)
        calls = [line for line in self.events().splitlines()
                 if line.startswith(('aws ecs wait ', 'aws ecs describe-services '))]
        self.assertEqual(len(calls), 12)
        self.assertEqual(sum('service-11' in line for line in calls), 6)

    def test_wait_reports_failed_rollout_in_later_batch(self):
        state = self.root / '.deploy-state'
        state.mkdir()
        (state / 'services').write_text(''.join(f'service-{i:02d}\n' for i in range(1, 12)))
        result = self.run_step('wait', FAIL_LAST_BATCH='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Rollout failed for: service-11', result.stdout)

    def test_old_push_command_cannot_bypass_schema_gate(self):
        result = self.run_step('push')
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.events(), '')


class WorkflowContractTests(unittest.TestCase):
    def test_schema_gate_precedes_live_promotion_and_rollout(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        commands = ['deploy.sh push-candidate', 'calendar_release.py schema', 'deploy.sh promote', 'deploy.sh roll']
        positions = [workflow.index(command) for command in commands]
        self.assertEqual(positions, sorted(positions))
        # Recording validation is now an additional blocking gate; retain every
        # existing security, Teams and schema dependency alongside it.
        needs_line = next(line for line in workflow.splitlines()
                          if line.strip().startswith('needs: [changes, backend'))
        needs = {item.strip() for item in needs_line.split('[', 1)[1].split(']', 1)[0].split(',')}
        self.assertEqual(needs, {'changes', 'backend', 'backend-tests', 'frontend', 'security',
                                'teams', 'release-guards', 'frontend-tests', 'architecture-acceptance', 'recording-checks', 'assignment-checks', 'session-attachments'})
        self.assertIn('uses: ./.github/workflows/recording-checks.yml', workflow)
        self.assertIn('uses: ./.github/workflows/session-attachment-checks.yml', workflow)

    def deploy_allowed(self, results, *, architecture='true', backend='true', frontend='true'):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        deploy = workflow.split('  deploy:\n', 1)[1]
        required = re.search(r'needs: \[([^]]+)\]', deploy).group(1).split(', ')
        self.assertIn('frontend-tests', required)
        self.assertIn('architecture-acceptance', required)
        self.assertIn('recording-checks', required)
        expression = deploy.split('    if: >-\n', 1)[1].split('    runs-on:', 1)[0]
        states = {name: results.get(name, 'success') for name in required}
        expression = expression.replace('!cancelled()', 'True').replace('github.ref', repr('refs/heads/main'))
        for value in ('failure', 'cancelled'):
            expression = expression.replace("!contains(needs.*.result, '" + value + "')", repr(value not in states.values()))
        for name, value in {'architecture': architecture, 'backend': backend, 'frontend': frontend}.items():
            expression = expression.replace('needs.changes.outputs.' + name, repr(value))
        expression = re.sub(r'needs\.([a-z-]+)\.result', lambda match: repr(states[match.group(1)]), expression)
        expression = expression.replace('&&', ' and ').replace('||', ' or ')
        return eval(' '.join(expression.split()), {'__builtins__': {}}, {})

    def test_failed_or_skipped_required_verification_blocks_release(self):
        self.assertTrue(self.deploy_allowed({}))
        for name in ('backend', 'backend-tests', 'frontend', 'frontend-tests', 'architecture-acceptance', 'security', 'teams', 'release-guards', 'recording-checks'):
            for outcome in ('failure', 'skipped', 'cancelled'):
                with self.subTest(job=name, outcome=outcome):
                    self.assertFalse(self.deploy_allowed({name: outcome}))
        self.assertTrue(self.deploy_allowed({'backend': 'skipped', 'backend-tests': 'skipped',
                                            'architecture-acceptance': 'skipped'}, architecture='false', backend='false'))

    def test_frontend_regression_has_no_failure_suppression(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        job = workflow.split('  frontend-tests:\n', 1)[1].split('  architecture-acceptance:', 1)[0]
        self.assertNotIn('continue-on-error', job)
        self.assertNotIn('|| true', job.split('- name: Unit tests', 1)[1].split('- name: Test summary', 1)[0])

    def test_architecture_acceptance_uses_exact_profile_and_candidate(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        job = workflow.split('  architecture-acceptance:\n', 1)[1].split('  teams:', 1)[0]
        self.assertIn('selection: [backend, frontend, static]', job)
        self.assertIn('python -B -I backend/phase1f_tests/image/run_release_acceptance.py --${{ matrix.selection }}', job)
        self.assertIn('ref: ${{ needs.changes.outputs.commit }}', job)
        for forbidden in ('secrets:', 'continue-on-error', '--group', '--frontend-file', 'docker pull', 'docker build'):
            self.assertNotIn(forbidden, job)

    def test_architecture_preflight_precedes_credentials_and_missing_marker_cannot_fall_back(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        self.assertIn('backend/curriculum_api/catalogue/infrastructure/calendar_country_reads.py', workflow)
        self.assertIn('ARCHITECTURE_RELEASE: ${{ needs.changes.outputs.architecture }}', workflow)
        deploy = workflow.split('  deploy:\n', 1)[1]
        self.assertLess(deploy.index('calendar_release.py operational-preflight'), deploy.index('configure-aws-credentials'))
        self.assertLess(deploy.index('calendar_release.py operational-preflight'), deploy.index('calendar_release.py schema'))

    def test_app_revision_is_pinned_and_only_merged_main_is_deployed(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        self.assertIn('git merge-base --is-ancestor "$COMMIT" origin/main', workflow)
        self.assertIn('COMMIT: ${{ needs.changes.outputs.commit }}', workflow)
        self.assertEqual(workflow.count('ref: ${{ env.CHECKOUT_REF }}'), 1)
        self.assertNotIn("github.ref == 'refs/heads/main' ||", workflow)
        # Older application rollback still checks out current deployment tooling.
        deploy = workflow.split('  deploy:\n', 1)[1]
        self.assertIn('ref: ${{ github.sha }}', deploy)

    def test_manual_rollback_never_becomes_a_false_changed_files_baseline(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        line = next(line for line in workflow.splitlines() if 'r=json.load(sys.stdin)["workflow_runs"]' in line)
        script = line.split("python3 -c '", 1)[1].split("'", 1)[0]
        for event, expected in (('push', COMMIT), ('workflow_dispatch', '')):
            result = subprocess.run([sys.executable, '-c', script],
                                    input=json.dumps({'workflow_runs': [{'event': event, 'head_sha': COMMIT}]}),
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), expected)


if __name__ == '__main__':
    unittest.main()
