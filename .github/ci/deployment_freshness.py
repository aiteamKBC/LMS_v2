"""Reject a queued deployment that no longer represents the latest main.

Run inside the deployment concurrency lock, before any AWS/live mutation.
Only an explicit workflow_dispatch ref may intentionally roll back an app.
The weekly scheduled rebuild is held to the same rule as a push: it may only
deploy the current head of main.
Remote Git history is read-only; no AWS calls or extra token permissions are needed.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys


class FreshnessError(RuntimeError):
    pass


def commit_sha(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-f0-9]{40}', value):
        raise FreshnessError('Expected a full release commit SHA.')
    return value


def is_ancestor(ancestor, descendant):
    try:
        result = subprocess.run(['git', 'merge-base', '--is-ancestor', ancestor, descendant],
                                capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise FreshnessError('Git ancestry verification could not run.') from None
    if result.returncode not in (0, 1):
        raise FreshnessError('Release ancestry is unavailable; full main history is required.')
    return result.returncode == 0


def latest_main():
    # Refresh after acquiring the deployment lock, not when parallel CI starts.
    # Explicit refspec updates the remote-tracking branch without switching HEAD.
    try:
        fetched = subprocess.run(['git', 'fetch', '--no-tags', 'origin',
                                  'refs/heads/main:refs/remotes/origin/main'],
                                 capture_output=True, text=True, timeout=60)
        if fetched.returncode:
            raise FreshnessError('Current main could not be fetched; deployment is blocked.')
        resolved = subprocess.run(['git', 'rev-parse', '--verify', 'refs/remotes/origin/main^{commit}'],
                                  capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        raise FreshnessError('Current main could not be verified; deployment is blocked.') from None
    if resolved.returncode:
        raise FreshnessError('Current main could not be resolved; full main history is required.')
    return commit_sha(resolved.stdout.strip())


def check_release(candidate, event, manual_ref):
    candidate = commit_sha(candidate)
    if event not in {'push', 'schedule', 'workflow_dispatch'}:
        raise FreshnessError('Only main pushes, the weekly rebuild or manual workflow dispatches may deploy.')
    main_head = latest_main()
    if not is_ancestor(candidate, main_head):
        raise FreshnessError('The release commit is not merged into main.')
    if manual_ref:
        if event != 'workflow_dispatch':
            raise FreshnessError('An explicit rollback ref requires a manual workflow dispatch.')
        return {'candidate': candidate, 'main': main_head, 'mode': 'explicit-manual-ref'}
    if candidate != main_head:
        raise FreshnessError(f'Blocked outdated release {candidate[:12]}: main is now {main_head[:12]}. '
                             'Use a manual ref only for an intentional rollback.')
    return {'candidate': candidate, 'main': main_head, 'mode': 'automatic-freshness'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--event', required=True)
    parser.add_argument('--manual-ref', default='')
    args = parser.parse_args(argv)
    try:
        proof = check_release(args.commit, args.event, args.manual_ref)
    except FreshnessError as exc:
        # A failure is intentional: a successful skipped release would become
        # the changed-files baseline even though its application was not shipped.
        print('::error::Deployment freshness check failed: ' + str(exc), file=sys.stderr)
        return 1
    state = Path('.deploy-state')
    state.mkdir(exist_ok=True)
    (state / 'freshness.json').write_text(json.dumps(proof, sort_keys=True) + '\n', encoding='utf-8')
    print('Deployment freshness verified: ' + json.dumps(proof, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
