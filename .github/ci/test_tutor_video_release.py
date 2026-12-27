"""Release isolation: AWS is mocked; no credentials or infrastructure changes."""
import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
spec = importlib.util.spec_from_file_location('tutor_video_release', Path(__file__).with_name('tutor_video_release.py'))
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class TutorReleaseTests(unittest.TestCase):
    def test_scheduler_memory_right_sizing_preserves_cpu_disk_command_and_dispatch_role(self):
        source={'taskRoleArn':'dispatch-role','cpu':'512','memory':'2048','family':'scheduler',
                'ephemeralStorage':{'sizeInGiB':50},'containerDefinitions':[{'name':'worker','cpu':0,
                'command':['python','manage.py','process_session_results','--scheduled'],'environment':[]}]}
        service={'taskDefinition':'current-worker'}
        def read(service_name,action,*args):
            return {'services':[service]} if action=='describe-services' else {'taskDefinition':source}
        with patch.object(release,'verified_image'),patch.object(release,'aws',side_effect=read), \
                patch.object(release,'aws_input',return_value={'taskDefinition':{'taskDefinitionArn':'new-worker'}}) as write:
            release.start_worker({'commit':'verified','original_task_role':'original-role','dispatcher':'dispatch-role'})
        registered=write.call_args.args[2]
        self.assertEqual(registered['memory'],'1024')
        self.assertEqual(registered['cpu'],'512')
        self.assertEqual(registered['ephemeralStorage'],{'sizeInGiB':50})
        self.assertEqual(registered['containerDefinitions'][0]['command'],source['containerDefinitions'][0]['command'])
        self.assertEqual(registered['taskRoleArn'],'dispatch-role')

    def test_processor_role_cannot_read_sources_or_other_lms_files(self):
        statement = release.cache_policy()['Statement'][0]
        self.assertEqual(statement['Resource'], f'arn:aws:s3:::{release.CACHE_BUCKET}/prepared/*')
        self.assertNotIn('*', statement['Action'])
        self.assertNotIn('s3:ListBucket', statement['Action'])

    def test_dispatcher_can_pass_only_the_two_dedicated_processor_roles(self):
        policy = release.scoped_dispatch_policy('execution-role', 'cache-role')
        statement = next(row for row in policy['Statement'] if row['Action'] == 'iam:PassRole')
        self.assertEqual(statement['Resource'], ['execution-role', 'cache-role'])
        self.assertEqual(statement['Condition']['StringEquals']['iam:PassedToService'], 'ecs-tasks.amazonaws.com')

    def test_existing_unowned_bucket_is_never_reconfigured(self):
        with patch.object(release, 'aws', return_value={'TagSet': []}), patch.object(release, 'aws_input') as write:
            with self.assertRaisesRegex(release.ReleaseError, 'not owned'):
                release.cache_bucket()
        write.assert_not_called()

    def test_recovery_bucket_is_private_encrypted_and_has_expiry(self):
        def read(service, action, *args):
            return {'get-bucket-tagging': {'TagSet': [release.OWNER_TAG]},
                    'get-bucket-location': {'LocationConstraint': release.REGION},
                    'get-bucket-versioning': {}}[action]
        with patch.object(release, 'aws', side_effect=read), patch.object(release, 'aws_input') as write:
            release.cache_bucket()
        calls = {call.args[1]: call.args[2] for call in write.call_args_list}
        self.assertTrue(all(calls['put-public-access-block']['PublicAccessBlockConfiguration'].values()))
        rules = calls['put-bucket-lifecycle-configuration']['LifecycleConfiguration']['Rules']
        self.assertEqual(rules[0]['Expiration']['Days'], 1)
        self.assertEqual(rules[0]['AbortIncompleteMultipartUpload']['DaysAfterInitiation'], 1)
        encryption = calls['put-bucket-encryption']['ServerSideEncryptionConfiguration']['Rules'][0]
        self.assertEqual(encryption['ApplyServerSideEncryptionByDefault']['SSEAlgorithm'], 'AES256')
