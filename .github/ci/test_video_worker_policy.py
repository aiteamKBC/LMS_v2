"""Adversarial model output and numeric auto-merge scope checks; no services."""
import ast
import difflib
import json
from pathlib import Path
import unittest

import video_worker_policy as policy
import video_worker_incidents as incidents

ROOT=Path(__file__).resolve().parents[2]


def diff(before,after,path=policy.AUTO_SOURCE):
    return ''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),
        fromfile='a/'+path,tofile='b/'+path))


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.before=(ROOT/policy.AUTO_SOURCE).read_text(encoding='utf-8')

    def test_only_bounded_numeric_retry_math_can_merge_automatically(self):
        after=self.before.replace('min(attempt - 1, 6)','min(attempt - 1, 5)')
        self.assertTrue(policy.numeric_retry_change_only(self.before,after))
        for change in (
            self.before.replace('minimum=60','minimum=0'),
            self.before.replace('maximum=3600','maximum=7200'),
            self.before.replace('delay < 0','delay < 1'),
            self.before.replace('provider_delay(failure)','0'),
            self.before.replace('minimum * 2','minimum / 2'),
            self.before+'\nimport os\n',
            self.before.replace('0.9 + 0.2','0.9 + float("nan")'),
        ):
            with self.subTest(change=len(change)):
                self.assertFalse(policy.numeric_retry_change_only(self.before,change))

    def test_model_cannot_edit_its_own_guard_workflows_prompts_or_other_features(self):
        for path in ('.github/workflows/video-worker-repair.yml','.github/ci/video_worker_policy.py',
            'AGENTS.md','backend/config/settings.py','backend/curriculum_api/migrations/0999_x.py',
            '../../outside.py','backend/curriculum_api/../config/settings.py'):
            with self.subTest(path=path),self.assertRaises(policy.RejectedPatch):
                policy.patch_paths(diff('old\n','new\n',path),ROOT)
        self.assertEqual(policy.patch_paths(diff('a\n','b\n'),ROOT),[policy.AUTO_SOURCE])

    def test_modes_renames_binary_and_credential_shaped_patch_content_are_rejected(self):
        for patch in ('GIT binary patch\n','deleted file mode 100644\n','new file mode 120000\n',
            'rename from a\n','old mode 100644\n',diff('a\n','AKIA'+'A'*16+'\n')):
            with self.subTest(patch=patch[:30]),self.assertRaises(policy.RejectedPatch):
                policy.patch_paths(patch,ROOT)

    def test_old_tests_cannot_be_removed_weakened_or_shadowed(self):
        before='import unittest\nclass T(unittest.TestCase):\n def test_old(self): self.assertTrue(True)\n'
        self.assertTrue(policy.existing_tests_preserved(before,before+' def test_new(self): self.assertEqual(1,1)\n'))
        for after in (before.replace('self.assertTrue(True)','pass'),before+' def setUp(self): pass\n',
            before+' def test_old(self): pass\n',before.replace('unittest.TestCase','object'),
            before+' @unittest.skip("skip")\n def test_new(self): pass\n'):
            self.assertFalse(policy.existing_tests_preserved(before,after))

    def test_result_requires_bound_revision_and_does_not_allow_hidden_commands(self):
        result={'outcome':'needs_human','summary':'Synthetic','reason':'No evidenced repair',
            'base_commit':'a'*40,'patch':'','checks':[]}
        self.assertEqual(policy.validate_result(result,'a'*40),result)
        for invalid in ({**result,'base_commit':'b'*40},{**result,'run':'echo bad'},
            {**result,'summary':{}},{**result,'patch':diff('a\n','b\n')},
            {**result,'checks':[{'command':'x','result':'assumed'}]}):
            with self.assertRaises(policy.RejectedPatch):policy.validate_result(invalid,'a'*40)

    def test_worker_and_reader_source_and_reason_allowlists_remain_identical(self):
        tree=ast.parse((ROOT/'backend/curriculum_api/recording_health.py').read_text(encoding='utf-8'))
        values={}
        for node in tree.body:
            if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
                if node.targets[0].id=='SOURCE_FILES':values['source']=set(ast.literal_eval(node.value))
                if node.targets[0].id=='REVIEW_REASONS':values['review']=set(ast.literal_eval(node.value.args[0]))
        self.assertEqual(values['source'],set(incidents.SOURCE_FILES))
        self.assertEqual(values['review']|{'unknown'},set(incidents.REVIEW_REASONS))
        for schema in ('result','review'):
            value=json.loads((ROOT/f'.github/codex/video-worker-{schema}.schema.json').read_text())
            self.assertIs(value['additionalProperties'],False)


if __name__=='__main__':unittest.main()
