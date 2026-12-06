"""deploy.sh resilience: lose one task after a deploy and require a healthy replacement."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

CI = Path(__file__).resolve().parent

# Fake AWS CLI. State lives in files under $FAKE:
#   counts/<service>   "running desired"
#   tasks/<service>    one "arn ip" per line (the RUNNING tasks)
#   replace_after      polls before a stopped task's replacement appears
#   health             target state reported for every task (healthy/unhealthy)
FAKE_AWS = r'''
echo "aws $*" >> "$EVENTS"
svc_arg() { local next=0; for a in "$@"; do [ "$next" = 1 ] && { echo "$a"; return; }; case "$a" in --services|--service-name) next=1;; esac; done; }
case "$1 $2" in
  'ecs list-services') ls "$FAKE/counts" | sed 's#^#arn:aws:ecs:x:1:service/c/#' | paste -sd '\t' -;;
  'ecs describe-services')
    s=$(svc_arg "$@")
    case "$*" in
      *loadBalancers*) printf 'tg-a\ttg-b\n';;
      *) tr ' ' '\t' < "$FAKE/counts/$s"; echo;;
    esac;;
  'ecs list-tasks')
    s=$(svc_arg "$@")
    if [ -f "$FAKE/pending/$s" ]; then
      left=$(cat "$FAKE/pending/$s")
      if [ "$left" -le 0 ]; then
        echo "arn:aws:ecs:x:1:task/c/replacement 10.0.9.9" >> "$FAKE/tasks/$s"; rm "$FAKE/pending/$s"
        read -r r d < "$FAKE/counts/$s"; echo "$((r + 1)) $d" > "$FAKE/counts/$s"
      else
        echo $((left - 1)) > "$FAKE/pending/$s"
      fi
    fi
    case "$*" in
      *'taskArns[0]'*) head -1 "$FAKE/tasks/$s" | cut -d' ' -f1;;
      *) cut -d' ' -f1 "$FAKE/tasks/$s" | paste -sd '\t' -;;
    esac;;
  'ecs stop-task')
    t=$(echo "$*" | sed 's/.*--task \([^ ]*\).*/\1/')
    for f in "$FAKE"/tasks/*; do
      if grep -q "^$t " "$f"; then
        s=$(basename "$f"); grep -v "^$t " "$f" > "$f.new" || true; mv "$f.new" "$f"
        read -r r d < "$FAKE/counts/$s"; echo "$((r - 1)) $d" > "$FAKE/counts/$s"
        cp "$FAKE/replace_after" "$FAKE/pending/$s"
      fi
    done
    echo "$t";;
  'ecs describe-tasks')
    for f in "$FAKE"/tasks/*; do while read -r arn ip; do
      case "$*" in *"$arn"*) printf '%s\tRUNNING\t%s\n' "$arn" "$ip";; esac
    done < "$f"; done;;
  'elbv2 describe-target-health') cat "$FAKE/health";;
esac
'''


class ResilienceCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / '.github/ci').mkdir(parents=True)
        (self.root / '.github/ci/deploy.sh').write_text((CI / 'deploy.sh').read_text(), encoding='utf-8', newline='\n')
        self.fake = self.root / 'fake'
        for folder in ('counts', 'tasks', 'pending'):
            (self.fake / folder).mkdir(parents=True)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        aws = self.bin / 'aws'
        aws.write_text('#!/usr/bin/env bash\nset -eu\n' + FAKE_AWS, encoding='utf-8', newline='\n')
        aws.chmod(0o700)
        self.events = self.root / 'events'
        self.bash = shutil.which('bash')
        self.set_replacement(after_polls=1, health='healthy')

    def service(self, name, running, desired=None):
        desired = running if desired is None else desired
        (self.fake / 'counts' / name).write_text(f'{running} {desired}\n')
        lines = ''.join(f'arn:aws:ecs:x:1:task/c/{name}-{i} 10.0.0.{i}\n' for i in range(running))
        (self.fake / 'tasks' / name).write_text(lines)

    def set_replacement(self, after_polls, health):
        (self.fake / 'replace_after').write_text(f'{after_polls}\n')
        (self.fake / 'health').write_text(health + '\n')

    def run_check(self, **env):
        full = dict(os.environ, PATH=f'{self.bin}{os.pathsep}{os.environ["PATH"]}', EVENTS=str(self.events),
                    FAKE=str(self.fake), ECS_CLUSTER='cluster', RESILIENCE_POLL='0', **env)
        return subprocess.run([self.bash, '.github/ci/deploy.sh', 'resilience'], cwd=self.root, env=full,
                              capture_output=True, text=True, timeout=60)

    def calls(self):
        return self.events.read_text() if self.events.exists() else ''

    def test_stops_one_task_of_the_busiest_api_and_passes_when_replaced(self):
        self.service('day-api', 3)
        self.service('learner-api', 2)
        self.service('session-worker', 5)  # not a web service: never chosen
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stops = [line for line in self.calls().splitlines() if 'ecs stop-task' in line]
        self.assertEqual(len(stops), 1)
        self.assertIn('--task arn:aws:ecs:x:1:task/c/day-api-0', stops[0])
        self.assertIn('deploy resiliency check', stops[0])
        self.assertIn('passed, day-api is back to 3 healthy tasks', result.stdout)
        self.assertIn('elbv2 describe-target-health --target-group-arn tg-b', self.calls())

    def test_skipped_when_no_api_runs_two_tasks(self):
        self.service('day-api', 1)
        self.service('learner-api', 1)
        self.service('session-worker', 3)
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('skipped', result.stdout)
        self.assertNotIn('stop-task', self.calls())

    def test_service_mid_scale_out_is_not_chosen(self):
        self.service('day-api', 3, desired=4)  # still starting a task
        self.service('learner-api', 2)
        result = self.run_check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('task/c/learner-api-0', self.calls())
        self.assertNotIn('task/c/day-api-0', [l for l in self.calls().splitlines() if 'stop-task' in l][0])

    def test_unhealthy_replacement_fails_the_deploy(self):
        self.service('day-api', 2)
        self.set_replacement(after_polls=0, health='unhealthy')
        result = self.run_check(RESILIENCE_TIMEOUT='2')
        self.assertEqual(result.returncode, 1)
        self.assertIn('did not get back to its healthy task count', result.stdout)

    def test_missing_replacement_fails_the_deploy(self):
        self.service('day-api', 2)
        self.set_replacement(after_polls=10 ** 6, health='healthy')
        result = self.run_check(RESILIENCE_TIMEOUT='2')
        self.assertEqual(result.returncode, 1)

    def test_can_be_switched_off(self):
        self.service('day-api', 3)
        result = self.run_check(RESILIENCE_CHECK='off')
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.calls(), '')

    def test_runs_after_the_watch_and_before_last_good_in_the_workflow(self):
        workflow = (CI.parent / 'workflows/deploy-aws.yml').read_text()
        order = [workflow.index(step) for step in
                 ('deploy.sh watch', 'deploy.sh resilience', 'deploy.sh mark-good', 'deploy.sh rollback')]
        self.assertEqual(order, sorted(order))


if __name__ == '__main__':
    unittest.main()
