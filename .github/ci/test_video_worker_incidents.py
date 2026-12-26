"""Sanitized fixtures; no GitHub, AWS, OpenAI, database or media calls."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
import hashlib
import subprocess
import unittest
from unittest.mock import patch

import video_worker_incidents as incidents

NOW=datetime(2026,12,1,12,tzinfo=timezone.utc)


def snapshot():
    return {'schema':1,'at':NOW.isoformat(),'truncated':False,'discovery':{'failed':0,'stale':0},
        'source_hashes':{name:'a'*64 for name in incidents.SOURCE_FILES},'rows':[{
            'id':'a'*24,'kind':'tutor','status':'failed','reason':'code_failure','error_type':'KeyError',
            'http_status':0,'stage':'publication','locations':['curriculum_api.session_bunny:publish_outcome:300'],
            'review_reason':'unknown','current_worker_failure':True,'age_seconds':7200,'idle_seconds':3600,
            'failures':5,'retry_in_seconds':600,'published':False,'component_linked':True,
            'transcript_ready':True,'captions_ready':False}]}


class IncidentTests(unittest.TestCase):
    def test_rolling_release_accepts_only_the_exact_legacy_or_layout_aware_source_bundle(self):
        for names in (incidents.SOURCE_FILES, incidents.LEGACY_SOURCE_FILES):
            value=snapshot();value['source_hashes']={name:'a'*64 for name in names}
            incidents.validate_snapshot(value,NOW)
            self.assertEqual(incidents.source_names(value['source_hashes']),sorted(names))
        value=snapshot();value['source_hashes'].pop('coach_api/recordings_jobs.py')
        with self.assertRaises(incidents.InvalidSnapshot):incidents.validate_snapshot(value,NOW)
        with self.assertRaises(incidents.InvalidSnapshot):incidents.deployed_source_commit({'../../private':'a'*64})

    def test_ready_video_caption_bug_needs_repeated_failures_before_paid_code_repair(self):
        value=snapshot();row=value['rows'][0]
        row.update(status='ready',published=True,component_linked=True,transcript_ready=True,
                   captions_ready=False,age_seconds=900,failures=1)
        self.assertEqual(incidents.group_incidents(value),{})
        row['failures']=3
        self.assertTrue(next(iter(incidents.group_incidents(value).values()))['can_propose'])

    def test_verified_render_replacement_resolves_the_retained_file_without_fake_publication(self):
        value=snapshot();row=value['rows'][0]
        row.update(status='replaced',reason='none',review_reason='verified_render_replacement',
                   published=False,component_linked=True,transcript_ready=True,captions_ready=True)
        checked=incidents.validate_snapshot(value,NOW)
        self.assertEqual(incidents.group_incidents(checked),{})
        self.assertTrue(incidents.confirmed_delivery(checked,[row['id']]))
        row['review_reason']='unknown'
        self.assertFalse(incidents.confirmed_delivery(value,[row['id']]))

    def test_multiple_lectures_share_one_code_incident_despite_line_number_changes(self):
        value=snapshot()
        second=deepcopy(value['rows'][0]);second['id']='b'*24
        second['locations']=['curriculum_api.session_bunny:publish_outcome:302']
        value['rows'].append(second)
        groups=incidents.group_incidents(incidents.validate_snapshot(value,NOW))
        self.assertEqual(len(groups),1)
        self.assertEqual(len(next(iter(groups.values()))['ids']),2)

    def test_healthy_or_provider_and_privacy_states_never_request_a_paid_repair(self):
        for reason in ('provider','privacy_review','configuration','source_unavailable'):
            value=snapshot();value['rows'][0]['reason']=reason
            group=next(iter(incidents.group_incidents(incidents.validate_snapshot(value,NOW)).values()))
            self.assertFalse(group['can_propose'])
        value=snapshot()
        value['rows'][0].update(status='ready',published=True,component_linked=True,transcript_ready=True,captions_ready=True)
        self.assertEqual(incidents.group_incidents(incidents.validate_snapshot(value,NOW)),{})

    def test_foreign_runtime_diagnostic_cannot_propose_against_the_current_worker(self):
        value=snapshot();value['rows'][0]['current_worker_failure']=False
        self.assertFalse(next(iter(incidents.group_incidents(value).values()))['can_propose'])
        owned=deepcopy(value['rows'][0]);owned.update(id='b'*24,current_worker_failure=True)
        value['rows'].append(owned)
        self.assertTrue(next(iter(incidents.group_incidents(value).values()))['can_propose'])

    def test_missing_camera_is_a_diagnostic_incident_even_after_file_delivery(self):
        for review in ('lecturer_identity_unverified','lecturer_camera_unconfirmed'):
            value=snapshot();value['rows'][0].update(status='ready',reason='privacy_review',error_type='Unknown',
                locations=[],review_reason=review,published=True,component_linked=True,transcript_ready=True,captions_ready=True)
            groups=incidents.group_incidents(incidents.validate_snapshot(value,NOW))
            self.assertEqual(len(groups),1)
            self.assertTrue(next(iter(groups.values()))['can_propose'])
            self.assertFalse(incidents.confirmed_delivery(value,['a'*24]))

    def test_known_layout_hold_can_request_diagnosis_without_approving_media(self):
        value=snapshot();value['rows'][0].update(reason='privacy_review',review_reason='shared_content_not_confirmed')
        self.assertTrue(next(iter(incidents.group_incidents(incidents.validate_snapshot(value,NOW)).values()))['can_propose'])
        value['rows'][0]['review_reason']='provider_access_requires_review'
        self.assertFalse(next(iter(incidents.group_incidents(value).values()))['can_propose'])

    def test_explicit_reviewed_exclusion_resolves_without_claiming_media_delivery(self):
        value=snapshot();value['rows'][0].update(status='excluded',reason='none',
            review_reason='prelecture_excluded',published=False,component_linked=True)
        incidents.validate_snapshot(value,NOW)
        self.assertEqual(incidents.group_incidents(value),{})
        self.assertTrue(incidents.confirmed_delivery(value,['a'*24]))
        value['rows'][0]['review_reason']='unknown'
        self.assertFalse(incidents.confirmed_delivery(value,['a'*24]))

    def test_cancellation_review_needs_an_excluded_status_to_resolve(self):
        value=snapshot()
        row=value['rows'][0]
        row.update(status='excluded',reason='none',review_reason='cancellation_excluded',published=False)
        incidents.validate_snapshot(value,NOW)
        self.assertEqual(incidents.group_incidents(value),{})
        self.assertTrue(incidents.confirmed_delivery(value,['a'*24]))
        row.update(status='failed',reason='privacy_review',age_seconds=900)
        self.assertFalse(incidents.confirmed_delivery(value,['a'*24]))
        self.assertTrue(incidents.group_incidents(value))

    def test_old_or_missing_diagnostics_require_attention_without_inventing_a_code_fix(self):
        value=snapshot();value['rows'][0].update(error_type='Unknown',locations=[],stage='unknown')
        self.assertFalse(next(iter(incidents.group_incidents(value).values()))['can_propose'])

    def test_ready_status_or_disappearance_cannot_close_an_incident(self):
        value=snapshot();value['rows'][0]['status']='ready'
        self.assertFalse(incidents.confirmed_delivery(value,['a'*24]))
        value['rows']=[];value['truncated']=True
        self.assertFalse(incidents.confirmed_delivery(value,['a'*24]))
        value=snapshot();value['rows'][0].update(published=True,component_linked=True,transcript_ready=True,captions_ready=True)
        self.assertTrue(incidents.confirmed_delivery(value,['a'*24]))
        self.assertFalse(incidents.confirmed_delivery(value,['a'*24,'b'*24]))

    def test_untrusted_fields_urls_stale_timestamps_and_nan_are_rejected_without_echoing_them(self):
        variants=[]
        raw=snapshot();raw['rows'][0]['raw_error']='PRIVATE';variants.append(raw)
        raw=snapshot();raw['rows'][0]['locations']=['https://PRIVATE/?secret=x'];variants.append(raw)
        raw=snapshot();raw['at']=(NOW-timedelta(hours=1)).isoformat();variants.append(raw)
        raw=snapshot();raw['rows'][0]['failures']=float('nan');variants.append(raw)
        raw=snapshot();raw['source_hashes']['../../PRIVATE']='a'*64;variants.append(raw)
        raw=snapshot();raw['rows'][0]['published']=1;variants.append(raw)
        for value in variants:
            with self.subTest(value=list(value)):
                with self.assertRaises(incidents.InvalidSnapshot) as caught:incidents.validate_snapshot(value,NOW)
                self.assertNotIn('PRIVATE',str(caught.exception))

    def test_source_history_match_uses_the_deployed_bundle_not_the_latest_commit_label(self):
        hashes={name:hashlib.sha256(('original:'+name).encode()).hexdigest() for name in incidents.SOURCE_FILES}
        def git_show(args,**kwargs):
            revision,path=args[-1].split(':',1)
            name=path.removeprefix('backend/')
            content=('changed:' if revision=='a'*40 else 'original:')+name
            return subprocess.CompletedProcess(args,0,stdout=content.encode(),stderr=b'')
        with patch.object(incidents.subprocess,'check_output',return_value='a'*40+'\n'+'b'*40+'\n'), \
                patch.object(incidents.subprocess,'run',side_effect=git_show):
            self.assertEqual(incidents.deployed_source_commit(hashes),'b'*40)


if __name__=='__main__':unittest.main()
