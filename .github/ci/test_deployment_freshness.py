"""Offline release regression: a late older run must not replace a newer one."""
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

CI = Path(__file__).resolve().parent
ROOT = CI.parent.parent
spec = importlib.util.spec_from_file_location('deployment_freshness', CI / 'deployment_freshness.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
OLD, NEW, NEXT = 'a' * 40, 'b' * 40, 'c' * 40


class FreshnessPolicyTests(unittest.TestCase):
    def setUp(self):
        history = [OLD, NEW, NEXT]

        def ancestor(first, second):
            if first not in history or second not in history:
                return False
            return history.index(first) <= history.index(second)

        self.ancestry = patch.object(guard, 'is_ancestor', side_effect=ancestor).start()
        self.current_main = patch.object(guard, 'latest_main', return_value=NEW).start()
        self.addCleanup(patch.stopall)

    def check(self, candidate, event='push', manual_ref=''):
        return guard.check_release(candidate, event, manual_ref)

    def test_older_queued_run_is_rejected_after_newer_run_succeeded(self):
        with self.assertRaisesRegex(guard.FreshnessError, 'Blocked outdated release'):
            self.check(OLD)
        self.current_main.assert_called_once()
        self.ancestry.assert_called_once_with(OLD, NEW)

    def test_later_descendant_and_same_revision_redeploy_are_allowed(self):
        for candidate in (NEW, NEXT):
            with self.subTest(candidate=candidate):
                self.current_main.return_value = candidate
                self.assertEqual(self.check(candidate)['main'], candidate)

    def test_explicit_manual_rollback_keeps_the_existing_recovery_path(self):
        self.assertEqual(self.check(OLD, 'workflow_dispatch', OLD)['mode'], 'explicit-manual-ref')
        self.ancestry.assert_called_once_with(OLD, NEW)

    def test_manual_run_without_a_ref_cannot_accidentally_roll_back(self):
        with self.assertRaises(guard.FreshnessError):
            self.check(OLD, 'workflow_dispatch')

    def test_push_cannot_use_manual_ref_to_bypass_freshness(self):
        with self.assertRaises(guard.FreshnessError):
            self.check(OLD, manual_ref=OLD)

    def test_manual_rollback_still_requires_a_commit_merged_into_main(self):
        with self.assertRaisesRegex(guard.FreshnessError, 'not merged into main'):
            self.check('d' * 40, 'workflow_dispatch', 'older-ref')
        self.ancestry.assert_called_once_with('d' * 40, NEW)

    def test_new_main_commit_after_ci_started_blocks_the_old_candidate(self):
        self.current_main.return_value = NEXT
        with self.assertRaisesRegex(guard.FreshnessError, 'Blocked outdated release'):
            self.check(NEW)

    def test_weekly_rebuild_deploys_only_the_current_main(self):
        self.assertEqual(self.check(NEW, 'schedule')['mode'], 'automatic-freshness')
        with self.assertRaisesRegex(guard.FreshnessError, 'Blocked outdated release'):
            self.check(OLD, 'schedule')
        with self.assertRaises(guard.FreshnessError):
            self.check(OLD, 'schedule', OLD)

    def test_weekly_rebuild_is_wired_as_a_fresh_backend_only_build(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        self.assertIn('cron: "0 9 * * 0"', workflow)
        self.assertIn("pull: ${{ github.event_name == 'schedule' }}", workflow)
        self.assertIn("no-cache: ${{ github.event_name == 'schedule' }}", workflow)
        diff = workflow.split('      - id: diff\n', 1)[1].split('  backend:\n', 1)[0]
        schedule = diff.split('if [ "$EVENT" = "schedule" ]', 1)[1].split('fi\n', 1)[0]
        self.assertIn('backend=true', schedule)
        self.assertIn('frontend=false', schedule)
        # The merged-main checks run before the schedule shortcut
        self.assertLess(diff.index('merge-base --is-ancestor'), diff.index('"schedule"'))

    def test_invalid_candidate_and_untrusted_event_are_blocked(self):
        for candidate, event in [('main', 'push'), (NEW, 'pull_request')]:
            with self.subTest(candidate=candidate, event=event), self.assertRaises(guard.FreshnessError):
                self.check(candidate, event)

    def test_failed_main_refresh_does_not_fall_back_to_allowing_a_release(self):
        self.current_main.side_effect = guard.FreshnessError('Main unavailable')
        with self.assertRaisesRegex(guard.FreshnessError, 'Main unavailable'):
            self.check(NEXT)


class MainRefreshTests(unittest.TestCase):
    def test_main_is_fetched_and_resolved_without_switching_the_candidate_checkout(self):
        responses = [subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0, stdout=NEW + '\n')]
        with patch.object(guard.subprocess, 'run', side_effect=responses) as run:
            self.assertEqual(guard.latest_main(), NEW)
        self.assertEqual(run.call_args_list[0].args[0], ['git', 'fetch', '--no-tags', 'origin',
                                                       'refs/heads/main:refs/remotes/origin/main'])
        self.assertEqual(run.call_args_list[1].args[0], ['git', 'rev-parse', '--verify', 'refs/remotes/origin/main^{commit}'])

    def test_failed_fetch_resolution_or_invalid_sha_blocks_deployment(self):
        cases = [
            [subprocess.CompletedProcess([], 1, stderr='synthetic-secret')],
            [subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 128)],
            [subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 0, stdout='main')],
        ]
        for responses in cases:
            with self.subTest(responses=responses), patch.object(guard.subprocess, 'run', side_effect=responses), self.assertRaises(guard.FreshnessError) as error:
                guard.latest_main()
            self.assertNotIn('synthetic-secret', str(error.exception))

    def test_git_unavailability_and_timeouts_fail_closed(self):
        for error in (OSError('synthetic-secret'), subprocess.TimeoutExpired('git', 20)):
            with self.subTest(error=type(error).__name__), patch.object(guard.subprocess, 'run', side_effect=error), self.assertRaises(guard.FreshnessError):
                guard.latest_main()


class GitAndEntryPointTests(unittest.TestCase):
    def test_git_failure_is_not_misread_as_non_ancestry(self):
        for status in (0, 1, 128):
            with self.subTest(status=status), patch.object(guard.subprocess, 'run', return_value=subprocess.CompletedProcess([], status)) as run:
                if status == 128:
                    with self.assertRaises(guard.FreshnessError):
                        guard.is_ancestor(OLD, NEW)
                else:
                    self.assertEqual(guard.is_ancestor(OLD, NEW), status == 0)
                self.assertEqual(run.call_args.args[0], ['git', 'merge-base', '--is-ancestor', OLD, NEW])

    def test_blocked_release_fails_without_creating_a_success_receipt(self):
        with patch.object(guard, 'check_release', side_effect=guard.FreshnessError('Blocked old run')), \
                patch.object(guard, 'Path') as path, patch('sys.stderr', new_callable=io.StringIO):
            self.assertEqual(guard.main(['--commit', OLD, '--event', 'push']), 1)
        path.assert_not_called()

    def test_allowed_release_records_only_non_secret_proof(self):
        proof = dict(candidate=NEXT, main=NEXT, mode='automatic-freshness')
        with patch.object(guard, 'check_release', return_value=proof), \
                patch.object(guard, 'Path') as path, patch('sys.stdout', new_callable=io.StringIO):
            self.assertEqual(guard.main(['--commit', NEXT, '--event', 'push']), 0)
        written = path.return_value.__truediv__.return_value.write_text.call_args.args[0]
        self.assertEqual(json.loads(written), proof)


class WorkflowWiringTests(unittest.TestCase):
    def test_guard_runs_inside_deploy_lock_before_credentials_or_any_live_mutation(self):
        workflow = (ROOT / '.github/workflows/deploy-aws.yml').read_text()
        deploy = workflow.split('  deploy:\n', 1)[1]
        self.assertIn('group: deploy-aws', deploy)
        self.assertIn('cancel-in-progress: false', deploy)
        guard_position = deploy.index('deployment_freshness.py --commit')
        for later in ('uses: aws-actions/configure-aws-credentials', 'deploy.sh push-candidate',
                      'calendar_release.py schema', 'deploy.sh promote', 'deploy.sh roll', 'deploy.sh frontend'):
            self.assertLess(guard_position, deploy.index(later))
        self.assertIn('fetch-depth: 0', deploy[:guard_position])
        self.assertNotIn('actions: read', deploy[:guard_position])
        self.assertIn('MANUAL_REF: ${{ inputs.ref }}', deploy)
        self.assertIn('.deploy-state/freshness.json', deploy)

    def test_new_checks_are_wired_into_pr_and_release_guards(self):
        workflow = (ROOT / '.github/workflows/calendar-deployment-checks.yml').read_text()
        self.assertIn("'.github/ci/deployment_freshness.py'", workflow)
        self.assertIn("'.github/ci/test_deployment_freshness.py'", workflow)
        self.assertIn("-p 'test_deployment_freshness.py' -v", workflow)


if __name__ == '__main__':
    unittest.main()
