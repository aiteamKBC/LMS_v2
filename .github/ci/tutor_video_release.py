"""Owner-run tutors processor rollout after the normal reviewed main deploy.

No application source, environment secrets or historical player is patched.
State contains operational identifiers only and belongs outside the checkout.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from calendar_release import ReleaseError, aws, aws_input, DEFINITION_FIELDS

REGION = 'eu-west-2'
ACCOUNT = '824892928722'
CLUSTER = 'lms-staging-cluster'
SERVICE = 'session-worker'
FAMILY = 'lms-staging-tutor-video'
DISPATCH_ROLE = 'lms-staging-tutor-video-dispatch'
EXECUTION_ROLE = 'lms-staging-tutor-video-execution'
OWNER_TAG = {'Key': 'lms:component', 'Value': 'tutor-video'}
SECRET_NAMES = {
    'Database_url', 'DATABASE_URL', 'DJANGO_SECRET_KEY', 'DJANGO_ALLOWED_HOSTS',
    'MICROSOFT_GRAPH_TENANT_ID', 'MICROSOFT_TENANT_ID', 'TENANTID',
    'MICROSOFT_GRAPH_CLIENT_ID', 'MICROSOFT_CLIENT_ID', 'CLIENTID',
    'MICROSOFT_GRAPH_CLIENT_SECRET', 'MICROSOFT_CLIENT_SECRET',
    'MICROSOFT_GRAPH_SCOPE', 'MICROSOFT_GRAPH_BASE_URL', 'MICROSOFT_GRAPH_TIMEZONE',
    'BUNNY_LIVE_STREAM_LIBRARY_ID', 'BUNNY_LIVE_STREAM_API_KEY',
    'BUNNY_LIVE_STREAM_TOKEN_KEY', 'BUNNY_LIVE_STREAM_TOKEN_AUTH_KEY',
    'BUNNY_STREAM_LIBRARY_ID', 'APP_URL', 'FRONTEND_URL',
}


def git(*args):
    result = subprocess.run(['git', *args], capture_output=True, timeout=30)
    if result.returncode:
        raise ReleaseError('Git release verification failed')
    return result.stdout


def verified_image(commit):
    if not re.fullmatch('[a-f0-9]{40}', commit):
        raise ReleaseError('An exact merged main commit is required')
    git('merge-base', '--is-ancestor', commit, 'origin/main')
    expected = git('show', commit + ':.github/ci/tutor_video_release.py').replace(b'\r\n', b'\n')
    if expected != Path(__file__).read_bytes().replace(b'\r\n', b'\n'):
        raise ReleaseError('This deployment helper differs from the merged main release')
    check = subprocess.run(['gh', 'run', 'list', '--repo', 'aiteamKBC/LMS_v2',
        '--workflow', 'deploy-aws.yml', '--commit', commit, '--json', 'conclusion,status', '--limit', '10'],
        capture_output=True, text=True, timeout=30)
    if check.returncode or not any(row.get('status') == 'completed' and row.get('conclusion') == 'success'
                                   for row in json.loads(check.stdout or '[]')):
        raise ReleaseError('The normal main deployment has not completed successfully')
    repository = ACCOUNT + '.dkr.ecr.' + REGION + '.amazonaws.com/lms-staging-backend'
    images = aws('ecr', 'describe-images', '--repository-name', 'lms-staging-backend',
                 '--image-ids', 'imageTag=' + commit)['imageDetails']
    if len(images) != 1:
        raise ReleaseError('The main image tag is not unique')
    digest = images[0]['imageDigest']
    task_ids = aws('ecs', 'list-tasks', '--cluster', CLUSTER, '--service-name', SERVICE)['taskArns']
    if not task_ids:
        raise ReleaseError('The existing session worker is not running')
    tasks = aws('ecs', 'describe-tasks', '--cluster', CLUSTER, '--tasks', *task_ids)['tasks']
    if any(len(task.get('containers', [])) != 1 or task['containers'][0].get('imageDigest') != digest
           for task in tasks):
        raise ReleaseError('Wait for the normal main deployment before provisioning the processor')
    return repository + '@' + digest


def trust():
    return {'Version': '2012-10-17', 'Statement': [{'Effect': 'Allow',
        'Principal': {'Service': 'ecs-tasks.amazonaws.com'}, 'Action': 'sts:AssumeRole',
        'Condition': {'StringEquals': {'aws:SourceAccount': ACCOUNT},
                      'ArnLike': {'aws:SourceArn': f'arn:aws:ecs:{REGION}:{ACCOUNT}:*'}}}]}


def role(name, policies, *, boundary=None):
    try:
        current = aws('iam', 'get-role', '--role-name', name)['Role']
    except ReleaseError as failure:
        if 'NoSuchEntity' not in str(failure):
            raise
        body = {'RoleName': name, 'AssumeRolePolicyDocument': json.dumps(trust()), 'Tags': [OWNER_TAG]}
        if boundary:
            body['PermissionsBoundary'] = boundary
        current = aws_input('iam', 'create-role', body)['Role']
    if OWNER_TAG not in current.get('Tags', []):
        raise ReleaseError('The destination IAM role is not owned by this processor rollout')
    existing = aws('iam', 'list-role-policies', '--role-name', name)['PolicyNames']
    attached = aws('iam', 'list-attached-role-policies', '--role-name', name)['AttachedPolicies']
    if set(existing) - set(policies) or attached:
        raise ReleaseError('Unexpected IAM permissions require review before rollout')
    if current.get('PermissionsBoundary', {}).get('PermissionsBoundaryArn') != boundary:
        raise ReleaseError('The IAM permissions boundary differs from the reviewed rollout')
    aws_input('iam', 'update-assume-role-policy', {'RoleName': name,
        'PolicyDocument': json.dumps(trust())})
    for key, document in policies.items():
        aws_input('iam', 'put-role-policy', {'RoleName': name, 'PolicyName': key,
                                          'PolicyDocument': json.dumps(document)})
    return current['Arn']


def scoped_dispatch_policy(execution_arn):
    # Derived with iam-policy-autopilot 0.4.0 from tutor_video_jobs.py and then
    # narrowed: one task family, one cluster and one exact execution role.
    return {'Version': '2012-10-17', 'Statement': [
        {'Effect': 'Allow', 'Action': 'ecs:RunTask',
         'Resource': f'arn:aws:ecs:{REGION}:{ACCOUNT}:task-definition/{FAMILY}:*',
         'Condition': {'ArnEquals': {'ecs:cluster': f'arn:aws:ecs:{REGION}:{ACCOUNT}:cluster/{CLUSTER}'}}},
        {'Effect': 'Allow', 'Action': 'ecs:DescribeTasks',
         'Resource': f'arn:aws:ecs:{REGION}:{ACCOUNT}:task/{CLUSTER}/*'},
        {'Effect': 'Allow', 'Action': 'iam:PassRole', 'Resource': execution_arn,
         'Condition': {'StringEquals': {'iam:PassedToService': 'ecs-tasks.amazonaws.com'}}},
    ]}


def provision(state_path, commit):
    image = verified_image(commit)
    service = aws('ecs', 'describe-services', '--cluster', CLUSTER, '--services', SERVICE)['services'][0]
    if (len(service.get('deployments', [])) != 1 or service['deployments'][0].get('rolloutState') != 'COMPLETED'
            or service['runningCount'] != service['desiredCount']):
        raise ReleaseError('Wait for a stable existing session worker')
    source = aws('ecs', 'describe-task-definition', '--task-definition', service['taskDefinition'])['taskDefinition']
    if len(source['containerDefinitions']) != 1 or source['networkMode'] != 'awsvpc':
        raise ReleaseError('Unsupported session worker topology')
    old = json.loads(state_path.read_text()) if state_path.exists() else {}
    original_role = old.get('original_task_role') or source['taskRoleArn']
    if original_role.endswith('/' + DISPATCH_ROLE):
        raise ReleaseError('The original worker task role must be recorded before reconfiguration')
    container = copy.deepcopy(source['containerDefinitions'][0])
    selected = [item for item in container.get('secrets', []) if item['name'] in SECRET_NAMES]
    selected_names = {item['name'] for item in selected}
    if not {'Database_url', 'DJANGO_SECRET_KEY', 'BUNNY_LIVE_STREAM_API_KEY'} <= selected_names:
        raise ReleaseError('The processor secret references are incomplete')
    roots = sorted({':'.join(item['valueFrom'].split(':')[:7]) for item in selected})
    if any(not value.startswith(f'arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:') for value in roots):
        raise ReleaseError('Unsupported processor secret reference')
    for secret in roots:
        if aws('secretsmanager', 'describe-secret', '--secret-id', secret).get('KmsKeyId'):
            raise ReleaseError('A custom secret KMS key needs a reviewed execution-role policy')
    log_options = container['logConfiguration']['options']
    log_group = log_options['awslogs-group']
    execution_policy = {'Version': '2012-10-17', 'Statement': [
        {'Effect': 'Allow', 'Action': 'ecr:GetAuthorizationToken', 'Resource': '*'},
        {'Effect': 'Allow', 'Action': ['ecr:BatchCheckLayerAvailability', 'ecr:GetDownloadUrlForLayer', 'ecr:BatchGetImage'],
         'Resource': f'arn:aws:ecr:{REGION}:{ACCOUNT}:repository/lms-staging-backend'},
        {'Effect': 'Allow', 'Action': ['logs:CreateLogStream', 'logs:PutLogEvents'],
         'Resource': f'arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{log_group}:log-stream:tutor-video/*'},
        {'Effect': 'Allow', 'Action': 'secretsmanager:GetSecretValue', 'Resource': roots}]}
    execution = role(EXECUTION_ROLE, {'processor-execution': execution_policy})
    parent_name = original_role.rsplit('/', 1)[-1]
    parent = aws('iam', 'get-role', '--role-name', parent_name)['Role']
    if aws('iam', 'list-attached-role-policies', '--role-name', parent_name)['AttachedPolicies']:
        raise ReleaseError('Review managed worker permissions before creating the dispatcher role')
    policies = {name: aws('iam', 'get-role-policy', '--role-name', parent_name, '--policy-name', name)['PolicyDocument']
                for name in aws('iam', 'list-role-policies', '--role-name', parent_name)['PolicyNames']}
    policies['tutor-video-dispatch'] = scoped_dispatch_policy(execution)
    dispatcher = role(DISPATCH_ROLE, policies,
        boundary=parent.get('PermissionsBoundary', {}).get('PermissionsBoundaryArn'))
    definition = {key: copy.deepcopy(source[key]) for key in DEFINITION_FIELDS if key in source}
    definition.pop('taskRoleArn', None)  # No AWS application credentials in the CPU task.
    definition.update(family=FAMILY, cpu='2048', memory='4096', executionRoleArn=execution)
    definition['ephemeralStorage'] = {'sizeInGiB': 30}
    container.update(name='worker', image=image, secrets=selected,
                     command=['python', '-u', 'manage.py', 'process_tutor_video', '--help'],
                     cpu=0, memoryReservation=3072, essential=True)
    for key in ('healthCheck', 'restartPolicy', 'memory'):
        container.pop(key, None)
    env = {item['name']: item['value'] for item in container.get('environment', [])
           if item['name'] in {'APP_URL', 'FRONTEND_URL', 'DJANGO_ALLOWED_HOSTS', 'AWS_DEFAULT_REGION'}}
    env.update(CURRICULUM_WARM='0', DJANGO_DEBUG='false', LOAD_METRIC_ENABLED='false',
               COUNTRY_HOLIDAY_AUTO_SYNC='false', ENGLAND_HOLIDAY_AUTO_SYNC='false',
               AZURE_MAIL_ENABLED='false', OMP_NUM_THREADS='2', OPENBLAS_NUM_THREADS='2')
    container['environment'] = [{'name': key, 'value': value} for key, value in env.items()
                                if key not in selected_names]
    container['logConfiguration']['options']['awslogs-stream-prefix'] = 'tutor-video'
    definition['containerDefinitions'] = [container]
    processor = aws_input('ecs', 'register-task-definition', definition)['taskDefinition']['taskDefinitionArn']
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({'commit': commit, 'image': image, 'processor': processor,
        'dispatcher': dispatcher, 'original_task_role': original_role,
        'previous_worker_definition': old.get('previous_worker_definition', source['taskDefinitionArn']),
        'network': service['networkConfiguration'], 'log_group': log_group}, indent=2))
    print(json.dumps({'processor': processor, 'concurrency': 1, 'activation': 'disabled until smoke passes'}))


def start_worker(state):
    verified_image(state['commit'])
    service = aws('ecs', 'describe-services', '--cluster', CLUSTER, '--services', SERVICE)['services'][0]
    source = aws('ecs', 'describe-task-definition', '--task-definition', service['taskDefinition'])['taskDefinition']
    if source['taskRoleArn'] not in (state['original_task_role'], state['dispatcher']):
        raise ReleaseError('The worker role changed after preparation')
    definition = {key: copy.deepcopy(source[key]) for key in DEFINITION_FIELDS if key in source}
    definition['taskRoleArn'] = state['dispatcher']
    container = definition['containerDefinitions'][0]
    env = {item['name']: item['value'] for item in container.get('environment', [])}
    env['TUTOR_VIDEO_DISPATCH_ENABLED'] = 'true'
    container['environment'] = [{'name': key, 'value': value} for key, value in env.items()]
    registered = aws_input('ecs', 'register-task-definition', definition)['taskDefinition']['taskDefinitionArn']
    aws('ecs', 'update-service', '--cluster', CLUSTER, '--service', SERVICE, '--task-definition', registered)
    print(json.dumps({'worker_definition': registered}))


def run(state, command):
    allowed = {'configure_tutor_video', 'create_tutor_video_smoke', 'show_tutor_video_job', 'process_tutor_video'}
    if not command or command[0] not in allowed:
        raise ReleaseError('Only reviewed tutor video management commands are supported')
    body = {'cluster': CLUSTER, 'taskDefinition': state['processor'], 'launchType': 'FARGATE',
        'platformVersion': 'LATEST', 'count': 1, 'networkConfiguration': state['network'],
        'clientToken': hashlib.sha256(os.urandom(32)).hexdigest(), 'startedBy': 'tutor-video-release',
        'overrides': {'containerOverrides': [{'name': 'worker', 'command': ['python', '-u', 'manage.py', *command]}]}}
    result = aws_input('ecs', 'run-task', body)
    if result.get('failures') or len(result.get('tasks', [])) != 1:
        raise ReleaseError('The one-off tutor command did not start')
    print(json.dumps({'task': result['tasks'][0]['taskArn']}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['provision', 'start-worker', 'run'])
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--commit')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    os.environ['AWS_DEFAULT_REGION'] = REGION
    if aws('sts', 'get-caller-identity')['Account'] != ACCOUNT:
        raise ReleaseError('Unexpected AWS account')
    if args.action == 'provision':
        provision(args.state, args.commit or '')
    else:
        state = json.loads(args.state.read_text())
        verified_image(state['commit'])
        if args.action == 'start-worker':
            start_worker(state)
        else:
            run(state, args.command[1:] if args.command[:1] == ['--'] else args.command)


if __name__ == '__main__':
    try:
        main()
    except ReleaseError as failure:
        raise SystemExit(str(failure)) from None
