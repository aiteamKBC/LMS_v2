"""Quality Hub AWS metadata preflight, for an already authenticated read-only AWS session.

Use the LMS Python environment (boto3). No Django, application endpoints, .env,
role creation, task definitions, log events, file writes, or AWS write operations.
Mandatory account + region + cluster bind the scope. Include the actual optional
resource names for exact checks. Omissions appear as "not_requested".
Only the SDK's existing AWS authentication is used. Do not pass credentials.

Read permissions, scoped wherever supported
    sts:GetCallerIdentity, ecs:DescribeClusters, ecs:DescribeServices
    ec2:DescribeSubnets, ec2:DescribeRouteTables, ec2:DescribeNatGateways,
    ec2:DescribeVpcEndpoints
    For --repo: ecr:DescribeRepositories
    For --log-group: logs:DescribeLogGroups
    For --state-bucket: s3:GetBucketLocation, s3:GetBucketPublicAccessBlock,
                        s3:GetEncryptionConfiguration

Exit 0 means the requested metadata checks returned information. This cannot
prove deployment readiness, IAM effectiveness, actual egress, workload health
or charges. Exit 1 indicates an incomplete check. Exit 2 means a scope stop.
"""
import argparse
import json
import logging
import re
import sys

UNKNOWN = 'unknown'
SKIP = 'not_requested'
ALLOWED = {
    'sts': ('get_caller_identity',),
    'ecs': ('describe_clusters', 'describe_services'),
    'ec2': ('describe_subnets', 'describe_route_tables',
            'describe_nat_gateways', 'describe_vpc_endpoints'),
    'ecr': ('describe_repositories',),
    'logs': ('describe_log_groups',),
    's3': ('get_bucket_location', 'get_public_access_block', 'get_bucket_encryption'),
}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        # Never echo an invalid argument. Only safe input names are shown.
        self.exit(2, 'Invalid arguments. Use --help. Never pass credentials.\n')


def parse(argv):
    parser = Parser(description=__doc__, allow_abbrev=False,
                    formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--account', required=True, help='Expected 12-digit AWS account ID')
    parser.add_argument('--region', required=True, help='Commercial region, e.g. eu-west-2')
    parser.add_argument('--cluster', required=True, help='LMS ECS cluster name, not ARN')
    parser.add_argument('--repo', help='Exact private ECR repository name')
    parser.add_argument('--log-group', help='Exact existing CloudWatch Logs group name')
    parser.add_argument('--state-bucket', help='Exact candidate S3 state bucket, same account and region')
    parser.add_argument('--subnets', help='Comma-separated proposed worker subnet IDs. Defaults to coach-jobs subnets as reference only.')
    args = parser.parse_args(argv)
    tests = {'account': '[0-9]{12}', 'cluster': '[a-zA-Z0-9_-]{1,255}',
             'region': '(?:ap|af|ca|eu|il|me|mx|sa|us)-[a-z]{2,12}-[1-9][0-9]?',
             'repo': r'[a-z0-9]+(?:[._/-][a-z0-9]+)*',
             'log_group': r'[a-zA-Z0-9_./#-]{1,512}',
             'state_bucket': '[a-z0-9][a-z0-9-]{1,61}[a-z0-9]'}
    for name, pattern in tests.items():
        value = getattr(args, name)
        if value is not None and not re.fullmatch(pattern, value):
            parser.error(name)
    if args.repo and not 2 <= len(args.repo) <= 256:
        parser.error('repo')
    if args.subnets is not None:
        args.subnets = args.subnets.split(',')
        if not valid_subnets(args.subnets):
            parser.error('subnets')
    return args


def valid_subnets(ids):
    return (isinstance(ids, list) and 1 <= len(ids) <= 16 and len(set(ids)) == len(ids)
            and all(re.fullmatch(r'subnet-(?:[a-f0-9]{8}|[a-f0-9]{17})', x) for x in ids))


def sdk(region):
    import boto3
    from botocore.config import Config
    config = Config(ignore_configured_endpoint_urls=True, connect_timeout=4, read_timeout=8,
                    retries={'mode': 'standard', 'total_max_attempts': 2})
    session = boto3.Session(region_name=region)
    if region not in session.get_available_regions('ecs', partition_name='aws'):
        raise ValueError('Unknown region')
    clients = {}

    def call(service, operation, **params):
        if operation not in ALLOWED.get(service, ()):
            raise ValueError('Read operation outside scope')
        if service not in clients:
            clients[service] = session.client(service, config=config)
        return getattr(clients[service], operation)(**params)
    return call


def read(call, service, op, **params):
    try:
        value = call(service, op, **params)
        if isinstance(value, dict) and not value.get('failures') and not value.get('nextToken') and not value.get('NextToken'):
            return value
    except Exception:
        pass  # No exceptions, request parameters or provider messages in the report.
    return {}


def count(value):
    return value if type(value) is int and value >= 0 else UNKNOWN


def select(value, choices):
    return value if value in choices else UNKNOWN


def routes(call, args, ids):
    # Bind EC2 reads to the selected subnets and their VPC. Never query hosts.
    net = dict(subnets=len(ids), vpc_verified=UNKNOWN, public_ip_auto_assign_count=UNKNOWN,
               subnets_using_nat=UNKNOWN, subnets_using_available_public_nat=UNKNOWN,
               subnets_with_s3_gateway_route=UNKNOWN)
    data = read(call, 'ec2', 'describe_subnets', SubnetIds=ids).get('Subnets', [])
    vpcs = {s.get('VpcId') for s in data}
    if (len(data) != len(ids) or {s.get('SubnetId') for s in data} != set(ids) or len(vpcs) != 1
            or not all(s.get('OwnerId') == args.account for s in data)):
        return net
    vpc = vpcs.pop()
    if not vpc or not re.fullmatch(r'vpc-[a-f0-9]+', vpc):
        return net
    net['vpc_verified'] = True
    if all(type(s.get('MapPublicIpOnLaunch')) is bool for s in data):
        net['public_ip_auto_assign_count'] = sum(s['MapPublicIpOnLaunch'] for s in data)
    filters = [{'Name':'vpc-id','Values':[vpc]}]
    tables = read(call, 'ec2', 'describe_route_tables', Filters=filters).get('RouteTables')
    if not tables:
        return net
    seen, main = {}, []
    for table in tables:
        if table.get('VpcId') != vpc or table.get('OwnerId') != args.account:
            return net
        for assoc in table.get('Associations', []):
            if not assoc.get('Main') and assoc.get('SubnetId') not in ids:
                continue
            if assoc.get('AssociationState', {}).get('State', 'associated') != 'associated':
                return net
            if assoc.get('Main'):
                main.append(table)
            else:
                if assoc['SubnetId'] in seen:
                    return net
                seen[assoc['SubnetId']] = table
    if len(main) != 1 and len(seen) != len(ids):
        return net
    selected = [seen.get(i) or main[0] for i in ids]
    if not all(t.get('RouteTableId') and isinstance(t.get('Routes'), list) for t in selected):
        return net
    defaults = [next((route for route in table['Routes']
                      if route.get('DestinationCidrBlock') == '0.0.0.0/0'
                      and route.get('State') == 'active'), {}) for table in selected]
    nat_ids = [r['NatGatewayId'] for r in defaults if r.get('NatGatewayId')]
    net['subnets_using_nat'] = len(nat_ids)
    if nat_ids:
        nat = read(call, 'ec2', 'describe_nat_gateways', NatGatewayIds=sorted(set(nat_ids))).get('NatGateways', [])
        if ({n.get('NatGatewayId') for n in nat} == set(nat_ids)
                and all(n.get('State') and n.get('ConnectivityType') and n.get('VpcId') == vpc for n in nat)):
            good = {n['NatGatewayId'] for n in nat if n['State']=='available' and n['ConnectivityType']=='public'}
            net['subnets_using_available_public_nat'] = sum(i in good for i in nat_ids)
    else:
        net['subnets_using_available_public_nat'] = 0
    service = 'com.amazonaws.' + args.region + '.s3'
    ep = read(call, 'ec2', 'describe_vpc_endpoints',
              Filters=filters+[{'Name':'service-name','Values':[service]}]).get('VpcEndpoints')
    if ep is not None:
        available = {(e.get('VpcEndpointId'), table_id) for e in ep
                     if e.get('VpcEndpointType')=='Gateway' and e.get('State')=='available'
                     and e.get('ServiceName')==service and e.get('VpcId')==vpc and e.get('VpcEndpointId')
                     for table_id in e.get('RouteTableIds', [])}
        net['subnets_with_s3_gateway_route'] = sum(
            any(r.get('State')=='active' and r.get('DestinationPrefixListId') and
                (r.get('GatewayId'), t['RouteTableId']) in available for r in t['Routes'])
            for t in selected)
    return net


def bucket(call, args):
    metadata = dict(Bucket=args.state_bucket, ExpectedBucketOwner=args.account)
    loc = read(call, 's3', 'get_bucket_location', **metadata)
    checks = dict(same_region=UNKNOWN, bucket_blocks_all_public_access_settings=UNKNOWN,
                  default_encryption=UNKNOWN)
    if 'LocationConstraint' not in loc:
        return checks
    region = loc['LocationConstraint'] or 'us-east-1'
    checks['same_region'] = ('eu-west-1' if region == 'EU' else region) == args.region
    if not checks['same_region']:
        return checks
    flags = read(call, 's3', 'get_public_access_block', **metadata).get('PublicAccessBlockConfiguration', {})
    keys = ('BlockPublicAcls', 'IgnorePublicAcls', 'BlockPublicPolicy', 'RestrictPublicBuckets')
    if all(type(flags.get(k)) is bool for k in keys):
        checks['bucket_blocks_all_public_access_settings'] = all(flags[k] for k in keys)
    rules = read(call, 's3', 'get_bucket_encryption', **metadata).get('ServerSideEncryptionConfiguration', {}).get('Rules', [])
    if len(rules)==1:
        checks['default_encryption'] = select(rules[0].get('ApplyServerSideEncryptionByDefault', {}).get('SSEAlgorithm'),
                                              ('AES256','aws:kms','aws:kms:dsse'))
    return checks


def audit(args, call):
    who = read(call, 'sts', 'get_caller_identity')
    if who.get('Account') != args.account:
        return {'stop':'account_unverified_or_mismatch'}, 2
    report = dict(account_verified=True, region=args.region, cluster=UNKNOWN, coach_jobs=UNKNOWN,
                  network=UNKNOWN, network_scope='candidate' if args.subnets else 'coach_reference_only',
                  ecr=SKIP, log_group=SKIP, state_bucket=SKIP)
    arn = 'arn:aws:ecs:' + args.region + ':' + args.account + ':cluster/' + args.cluster
    clusters = read(call,'ecs','describe_clusters',clusters=[arn]).get('clusters', [])
    ids = args.subnets
    if len(clusters) == 1 and clusters[0].get('clusterArn') == arn:
        cluster = clusters[0]
        report['cluster'] = select(cluster.get('status'), ('ACTIVE','INACTIVE','FAILED','PROVISIONING','DEPROVISIONING'))
        if report['cluster'] == 'ACTIVE':
            rows = read(call, 'ecs', 'describe_services', cluster=arn, services=['coach-jobs']).get('services', [])
            if len(rows)==1 and rows[0].get('serviceName')=='coach-jobs' and rows[0].get('clusterArn')==arn:
                service = rows[0]
                strategy = service.get('capacityProviderStrategy', [])
                kind = select(service.get('launchType'), ('FARGATE','EC2','EXTERNAL','MANAGED_INSTANCES'))
                if strategy:
                    kinds = set(s.get('capacityProvider') for s in strategy)
                    kind = sorted(kinds) if kinds <= {'FARGATE', 'FARGATE_SPOT'} else 'other_provider'
                network = service.get('networkConfiguration', {}).get('awsvpcConfiguration', {})
                report['coach_jobs'] = dict(
                    status=select(service.get('status'), ('ACTIVE','DRAINING','INACTIVE')),
                    desired=count(service.get('desiredCount')), running=count(service.get('runningCount')),
                    pending=count(service.get('pendingCount')), capacity=kind,
                    public_ip=select(network.get('assignPublicIp'), ('ENABLED','DISABLED')))
                ids = ids or network.get('subnets')
    if valid_subnets(ids):
        report['network'] = routes(call,args,ids)
    if args.repo:
        report['ecr'] = UNKNOWN
        items = read(call, 'ecr', 'describe_repositories',
                     registryId=args.account, repositoryNames=[args.repo]).get('repositories', [])
        if len(items)==1 and items[0].get('repositoryName')==args.repo and items[0].get('registryId')==args.account:
            report['ecr'] = dict(repository_found=True, tag_policy=select(items[0].get('imageTagMutability'),
                                   ('IMMUTABLE','MUTABLE','IMMUTABLE_WITH_EXCLUSION','MUTABLE_WITH_EXCLUSION')))
    if args.log_group:
        report['log_group'] = UNKNOWN
        groups = read(call,'logs','describe_log_groups',logGroupIdentifiers=[args.log_group],
                      includeLinkedAccounts=False).get('logGroups', [])
        if len(groups)==1 and groups[0].get('logGroupName')==args.log_group:
            row = groups[0]
            report['log_group'] = dict(found=True, retention_days=count(row['retentionInDays']) if
                                       'retentionInDays' in row else 'no_expiry')
    if args.state_bucket:
        report['state_bucket'] = bucket(call,args)
    report['scope'] = 'Metadata only. Unknown includes blocked calls. No proof of IAM permissions, egress, actual usage or deployment readiness.'
    return report, int('"unknown"' in json.dumps(report))


def main():
    args = parse(sys.argv[1:])
    logging.disable(logging.CRITICAL)
    try:
        report, code = audit(args, sdk(args.region))
    except ImportError:
        report, code = {'stop':'use_the_LMS_environment_with_boto3'}, 2
    except Exception:
        report, code = {'stop':'unable_to_verify_aws_metadata'}, 2
    print(json.dumps(report, indent=2))
    return code


if __name__ == '__main__':
    sys.exit(main())
