"""Release history, deploy pause and rollback planning for production.

Used by deploy-aws.yml (records each release that passed every check, honours
the pause) and rollback-production.yml (the manual rollback button).

Every proven release is kept in the frontend bucket as a pair:
  _releases/good/<UTC time>-<commit>/release.json   image digest, commit, page hash
  _releases/good/<UTC time>-<commit>/index.html     the page that was live with it
  _releases/state.json                              deploy pause
Nothing here is secret, nothing is ever deleted, and the database is not touched.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.request

PREFIX = '_releases/'
GOOD = PREFIX + 'good/'
STATE_KEY = PREFIX + 'state.json'
LOCAL = Path('.deploy-state')
APPROVAL_ENVIRONMENT = 'production-rollback'
RELEASE_ID = re.compile(r'\d{8}T\d{6}Z-[a-f0-9]{40}')
DIGEST = re.compile(r'sha256:[a-f0-9]{64}')
SHA = re.compile(r'[a-f0-9]{40}')


class RollbackError(RuntimeError):
    pass


def aws(*args, data=None):
    try:
        result = subprocess.run(['aws', *args], input=data, capture_output=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        raise RollbackError(f'AWS {args[0]} {args[1]} could not run.') from None
    if result.returncode:
        detail = result.stderr.decode('utf-8', 'replace').strip().splitlines()
        raise RollbackError(f'AWS {args[0]} {args[1]} failed: ' + (detail[-1] if detail else 'no details'))
    return result.stdout


def bucket():
    return os.environ['BUCKET']


def list_keys(prefix):
    out = aws('s3api', 'list-objects-v2', '--bucket', bucket(), '--prefix', prefix,
              '--query', 'Contents[].Key', '--output', 'json')
    return json.loads(out or b'null') or []


def read_object(key):
    return aws('s3', 'cp', f's3://{bucket()}/{key}', '-', '--only-show-errors')


def write_object(key, data, content_type):
    aws('s3', 'cp', '-', f's3://{bucket()}/{key}', '--content-type', content_type,
        '--cache-control', 'no-store', '--only-show-errors', data=data)


# ---- deploy pause ----

def read_state():
    # Listing first separates "never written" from "could not be read":
    # an unreadable pause must stop a deploy, not let it through.
    if STATE_KEY not in list_keys(STATE_KEY):
        return {}
    try:
        state = json.loads(read_object(STATE_KEY))
    except ValueError:
        raise RollbackError('The deploy pause record is unreadable.') from None
    if not isinstance(state, dict):
        raise RollbackError('The deploy pause record is unreadable.')
    return state


def write_state(state):
    write_object(STATE_KEY, json.dumps(state, sort_keys=True).encode(), 'application/json')


def guard():
    state = read_state()
    if state.get('paused'):
        raise RollbackError('Deploys are paused since the rollback of ' + str(state.get('at')) + '. Fix or revert the '
                            'problem on main, then run "Rollback production" with action "resume deploys".')
    everything = os.environ.get('BACKEND') == 'true' and os.environ.get('FRONTEND') == 'true'
    if state.get('full_deploy_required') and not everything:
        raise RollbackError('The first deploy after a rollback must ship the backend and the frontend. '
                            'Start it with CI/CD > Run workflow and leave "ref" empty.')
    print('Deploys are not paused')


# ---- releases ----

def image_details(tag=None, digest=None):
    image = f'imageTag={tag}' if tag else f'imageDigest={digest}'
    try:
        out = aws('ecr', 'describe-images', '--repository-name', os.environ['ECR_REPOSITORY'],
                  '--image-ids', image, '--query', 'imageDetails[0]', '--output', 'json')
    except RollbackError as exc:
        if 'ImageNotFoundException' in str(exc):
            return None
        raise
    return json.loads(out or b'null')


def live():
    image = image_details(tag=os.environ['IMAGE_TAG'])
    if not image:
        raise RollbackError('The live image was not found.')
    page = read_object('index.html')
    return {'digest': image['imageDigest'], 'page': page, 'tags': image.get('imageTags') or [],
            'index_sha256': hashlib.sha256(page).hexdigest()}


def releases():
    """Proven releases, newest first."""
    found = []
    for key in list_keys(GOOD):
        parts = key[len(GOOD):].split('/')
        if len(parts) == 2 and parts[1] == 'release.json' and RELEASE_ID.fullmatch(parts[0]):
            release = json.loads(read_object(key))
            if (DIGEST.fullmatch(release.get('digest', '')) and SHA.fullmatch(release.get('commit', ''))
                    and release.get('index_sha256')):
                found.append(dict(release, id=parts[0]))
    return sorted(found, key=lambda item: item['id'], reverse=True)


def same(release, current):
    return (release['digest'], release['index_sha256']) == (current['digest'], current['index_sha256'])


def record(commit):
    """Store what is live now; the caller has just proven it."""
    if not SHA.fullmatch(commit or ''):
        raise RollbackError('Expected a full release commit SHA.')
    current = live()
    good = image_details(tag='last-good')
    if not good or good['imageDigest'] != current['digest']:
        raise RollbackError('The live image is not the last-good image, so it was not recorded.')
    release_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + commit
    write_object(GOOD + release_id + '/index.html', current['page'], 'text/html')
    # Written last: a release without this file is ignored
    write_object(GOOD + release_id + '/release.json', json.dumps({
        'commit': commit, 'digest': current['digest'], 'index_sha256': current['index_sha256'],
    }, sort_keys=True).encode(), 'application/json')
    print('Recorded release ' + release_id)


def commit_of(tags):
    # The candidate tag names the exact build; a plain commit tag may name an earlier one
    for pattern in (r'candidate-([a-f0-9]{40})-\d+-\d+', r'([a-f0-9]{40})'):
        for tag in tags:
            match = re.fullmatch(pattern, tag)
            if match:
                return match.group(1)
    return ''


def bootstrap():
    """Before the first deploy that keeps history: record what is live."""
    if releases():
        print('Release history exists')
        return
    record(commit_of(live()['tags']))


def choose(history, current, state, version):
    if version:
        if not re.fullmatch(r'[a-f0-9]{7,40}', version):
            raise RollbackError('Version must be 7 to 40 characters of a commit SHA.')
        matches = [item for item in history if item['commit'].startswith(version)]
        if not matches:
            raise RollbackError(f'{version} is not a version that passed a full deploy. Run "preview" to see the list.')
        if len({item['commit'] for item in matches}) > 1:
            raise RollbackError(f'{version} matches several versions; use more characters.')
        target = matches[0]
        if not image_details(digest=target['digest']):
            raise RollbackError(f'The stored image of {version} no longer exists.')
        return target
    position = next((i for i, item in enumerate(history) if same(item, current)), None)
    if position is not None:
        candidates = [item for item in history[position + 1:] if not same(item, current)]
    else:
        # An unfinished rollback leaves a mix of two versions: finish that one
        # instead of picking the version it was leaving.
        unfinished = [item for item in history if state.get('paused') and item['id'] == state.get('target')]
        candidates = unfinished or history
    # Never offer by default a version that was already rolled back from
    bad = state.get('rolled_back_from') or []
    for item in candidates:
        if item['id'] in bad:
            continue
        if image_details(digest=item['digest']):
            return item
    raise RollbackError('No earlier proven version is stored yet.')


def migrations_between(target_commit, live_commit):
    result = subprocess.run(['git', 'diff', '--name-only', target_commit, live_commit, '--', 'backend'],
                            capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise RollbackError('The two versions could not be compared in Git.')
    return [name for name in result.stdout.splitlines()
            if re.search(r'/migrations/(?!__init__)[^/]+\.py$', name)]


def approval_required():
    """GitHub creates a missing environment without protection, so check it."""
    request = urllib.request.Request(
        'https://api.github.com/repos/' + os.environ['GITHUB_REPOSITORY'] + '/environments/' + APPROVAL_ENVIRONMENT,
        headers={'Authorization': 'Bearer ' + os.environ['GH_TOKEN'], 'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            rules = json.load(response).get('protection_rules') or []
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise RollbackError('The approval setting could not be checked.') from None
    except (OSError, ValueError):
        raise RollbackError('The approval setting could not be checked.') from None
    return any(rule.get('type') == 'required_reviewers' and rule.get('reviewers') for rule in rules)


def append(variable, text):
    path = os.environ.get(variable)
    if path:
        with open(path, 'a', encoding='utf-8') as handle:
            handle.write(text + '\n')


def report(text):
    print(text)
    append('GITHUB_STEP_SUMMARY', text + '\n')


def label(release):
    when = datetime.strptime(release['id'][:16], '%Y%m%dT%H%M%SZ').strftime('%d %b %Y %H:%M UTC')
    return f"`{release['commit'][:8]}` (proven {when})"


def plan():
    action = os.environ['ACTION']
    if action not in ('preview', 'rollback', 'resume deploys'):
        raise RollbackError('Unknown action.')
    protected = approval_required()
    if not protected:
        message = (f'Approval is not set up: add a required reviewer to the "{APPROVAL_ENVIRONMENT}" environment '
                   '(repository Settings > Environments).')
        if action != 'preview':
            raise RollbackError(message)
        report('**Warning:** ' + message)
    state = read_state()
    if action == 'resume deploys':
        if not state.get('paused'):
            raise RollbackError('Deploys are not paused.')
        report('Deploys will be allowed again. Main must already contain the fix or the revert.')
        return
    if action == 'rollback':
        if os.environ.get('CONFIRM') != 'ROLLBACK':
            raise RollbackError('Type ROLLBACK in the confirm box.')
        if not os.environ.get('REASON', '').strip():
            raise RollbackError('Give a short reason.')

    history, current = releases(), live()
    now = next((item for item in history if same(item, current)), None)
    report('**Live now:** ' + (label(now) if now else 'not a recorded version'))
    report('**Deploys paused:** ' + ('yes' if state.get('paused') else 'no'))
    report('**Proven versions, newest first**\n\n' + ('\n'.join(
        f"- {label(item)}{' - live' if item is now else ''}"
        f"{' - rolled back from' if item['id'] in (state.get('rolled_back_from') or []) else ''}"
        for item in history[:15]) or '- none yet'))
    try:
        target = choose(history, current, state, os.environ.get('VERSION', '').strip().lower())
    except RollbackError as exc:
        if action != 'preview':
            raise
        report('**A rollback is not possible now:** ' + str(exc))
        return
    report('**Rollback target:** ' + label(target))

    live_commit = (now or {}).get('commit') or commit_of(current['tags']) or 'HEAD'
    changed = migrations_between(target['commit'], live_commit)
    if changed:
        report('**Database warning:** these migration files differ between the two versions. The database is NOT '
               'rolled back, so the older code must work with it as it is now.\n\n'
               + '\n'.join(f'- `{name}`' for name in changed))
        if action == 'rollback' and os.environ.get('DATABASE_CHECKED') != 'true':
            raise RollbackError('Migrations differ. Review them, then tick "database changes checked".')
    else:
        report('**Database:** no migration files differ between the two versions.')
    append('GITHUB_OUTPUT', f"target={target['id']}\ncommit={target['commit']}\n"
                            f"live_digest={current['digest']}\nlive_index={current['index_sha256']}")


def prepare():
    """After approval, inside the deploy lock: recheck, pause deploys, fetch the target."""
    target_id = os.environ['TARGET']
    if not RELEASE_ID.fullmatch(target_id):
        raise RollbackError('Invalid rollback target.')
    current = live()
    if (current['digest'], current['index_sha256']) != (os.environ['LIVE_DIGEST'], os.environ['LIVE_INDEX']):
        raise RollbackError('The live version changed after this rollback was planned. Nothing was changed; run it again.')
    target = next((item for item in releases() if item['id'] == target_id), None)
    if not target or not image_details(digest=target['digest']):
        raise RollbackError('The rollback target is no longer stored.')
    state = read_state()
    left = next((item['id'] for item in releases() if same(item, current)), None)
    bad = [item for item in state.get('rolled_back_from') or [] if item != target_id]
    if left and left != target_id and left not in bad:
        bad.append(left)
    page = read_object(GOOD + target_id + '/index.html')
    if hashlib.sha256(page).hexdigest() != target['index_sha256']:
        raise RollbackError('The stored page does not match its record.')
    LOCAL.mkdir(exist_ok=True)
    (LOCAL / 'target-index.html').write_bytes(page)
    (LOCAL / 'target-digest').write_text(target['digest'] + '\n', encoding='utf-8')
    write_state({'paused': True, 'full_deploy_required': True, 'target': target_id,
                 'rolled_back_from': bad,
                 'at': datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')})
    report('Deploys are paused; rolling back to ' + label(target))


def resume():
    state = read_state()
    write_state(dict(state, paused=False, full_deploy_required=True))
    report('Deploys are allowed again. Now deploy main: **CI/CD > Run workflow**, leave "ref" empty.')


def record_deploy(commit):
    record(commit)
    state = read_state()
    if state.get('full_deploy_required') and not state.get('paused'):
        write_state(dict(state, full_deploy_required=False))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['guard', 'bootstrap', 'record', 'plan', 'prepare', 'resume'])
    command = parser.parse_args(argv).command
    try:
        if command == 'record':
            record_deploy(os.environ['COMMIT'])
        else:
            {'guard': guard, 'bootstrap': bootstrap, 'plan': plan, 'prepare': prepare, 'resume': resume}[command]()
    except RollbackError as exc:
        print('::error::' + str(exc), file=sys.stderr)
        append('GITHUB_STEP_SUMMARY', '**Stopped:** ' + str(exc) + '\n')
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
