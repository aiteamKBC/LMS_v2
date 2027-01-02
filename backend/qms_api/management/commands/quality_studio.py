"""An explicit, one-batch approval. The default operation has no side effects."""
from contextlib import closing
from tempfile import TemporaryDirectory
import os
import sys
from uuid import UUID

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError
import psycopg

from qms_api.video.core import digest,timecode
from qms_api.quality_stream.client import BunnyClient, COLLECTIONS, StreamError
from qms_api.quality_stream.intake import check, content, private_root, verify_database
from qms_api.quality_stream.schema import SafetyError
from qms_api.quality_stream.studio_media import binary, plan, probe, render, suggestion, transcript, TYPES
from qms_api.quality_stream.studio_registry import stage, validate
from qms_api.quality_stream.studio_views import can_send, configured, connection
from qms_api.quality_stream.views import dispatch


class Command(BaseCommand):
    requires_system_checks=[]
    help='Quality Hub | preview verifies temporary local clips. wizard asks before publishing one batch.'

    def add_arguments(self, parser):
        parser.add_argument('action',nargs='?',default='status',
                            choices=['status','cues','plan','stage','publish','preview','wizard'])
        parser.add_argument('--target')
        parser.add_argument('--actor',type=UUID)
        parser.add_argument('--login-id',type=int)
        parser.add_argument('--filename',help='Approved standalone MP4 basename in the private root.')
        parser.add_argument('--kind',choices=['general',*TYPES])
        parser.add_argument('--started-at',help='Recording start with UTC offset.')
        parser.add_argument('--full',action='store_true',help='Explicit export of the complete video.')
        parser.add_argument('--vtt',help='Same-clock WebVTT basename.')
        parser.add_argument('--moment',action='append',default=[],help='Reviewed zero-based cue range e.g. positive:0-1, negative:4-4 or auto:2-3.')
        parser.add_argument('--review',help='Reviewed decisions JSON bound to the two input hashes.')
        parser.add_argument('--rubric',default='session-v1')
        parser.add_argument('--hours',default=168,type=int)
        parser.add_argument('--approve',help='Exact plan code after verifying rights, content and recipients.')

    def handle(self,action,**args):
        try:
            return self.execute_batch(action,args)
        except (StreamError,SafetyError) as exc:
            raise CommandError(str(exc)) from None
        except (EOFError,KeyboardInterrupt):
            raise CommandError('Interrupted. Inspect the library before trying again.') from None
        except (DatabaseError,psycopg.Error,ValueError,KeyError,TypeError,OSError,ArithmeticError):
            raise CommandError('Check media, time, permissions and database. Inspect the library before retry.') from None

    def cues(self,opts):
        sha,ms=content(opts['filename'])
        tx,cues=transcript(opts['vtt'],ms)
        self.stdout.write(f'MP4 SHA256 {sha}\nVTT SHA256 {tx}')
        for c in cues:
            hint=suggestion(c['text'])
            label=f" | suggest {hint} (auto:{c['index']}-{c['index']})" if hint else ''
            self.stdout.write(f"{c['index']:5}  {timecode(c['start'])} - {timecode(c['end'])}{label}")
        return 'Review suggestions against the original. No automatic selection or scoring.'

    def prompt(self,db,o,target):
        check(sys.stdin.isatty(),'interactive_terminal_required')
        private_root()
        if db is not None:
            staff=db.execute("""SELECT id, username FROM quality_hub.quality_user
                WHERE is_active AND (is_staff OR is_superuser) ORDER BY id LIMIT 2""").fetchall()
            if len(staff)==1:
                actor,name=staff[0]
                check(name and name.isprintable(),'invalid_operator')
                check(input(f'Authorized to act as {name} on {target}? Type YES: ').strip()=='YES','cancelled')
                o['actor']=actor
            else:
                o['actor']=UUID(input('Your authorized Quality Hub staff UUID: ').strip())
            o['target']=target
            o['login_id']=int(input('Your own LMS login ID shown in the Video clip library: ').strip())
        o['filename']=input('Approved MP4 filename inside the private folder: ').strip()
        o['kind']=input('Type (general / live / pr / mcm / coaching): ').strip().lower()
        if o['kind']!='general':
            check(o['kind'] in TYPES,'unknown_session_kind')
            o['started_at']=input('Session start e.g. 2026-12-20T12:00:00+00:00: ').strip()
            o['vtt']=input('WebVTT filename for clips (blank for full recording only): ').strip()
            if o['vtt']:
                o['review']=input('Approved review JSON filename (blank to choose cue ranges): ').strip()
                if not o['review']:
                    self.cues(o)
                    o['moment']=input('Reviewed cues, e.g. auto:0-1 negative:4-6: ').split()
                    check(o['moment'],'no_moments_selected')
        o['full']=input('Include full video (sessions link only, new general may upload)? Type FULL or press Enter to exclude: ').strip()=='FULL'

    def execute_batch(self,action,o):
        if action in ('wizard','preview'):
            check(not any(o.get(k) for k in ('actor','login_id','target','filename','kind','started_at',
                'full','vtt','review','moment','approve')),'wizard_does_not_accept_source_arguments')
        if action=='cues':
            return self.cues(o)
        if action=='preview':
            self.prompt(None,o,None)
            p=self.inputs(o)
            if p.cuts:
                with TemporaryDirectory(dir=private_root()) as tmp:
                    render(p,tmp)
            else:
                probe(private_root()/p.filename,p.ms)
            self.describe(p)
            return 'Verified locally. No database, approval, upload or retained output.'
        db=connection()
        target=verify_database(db)
        if action=='status':
            self.stdout.write(f'{target} | installed | library 857938')
            for name,test in [('Private media folder',private_root),('FFmpeg',lambda:binary('ffmpeg')),
                              ('FFprobe',lambda:binary('ffprobe'))]:
                try:
                    test()
                    self.stdout.write(name+' OK')
                except (OSError,StreamError):
                    self.stdout.write(name+' missing / check permissions')
            self.stdout.write('Private playback configuration '+('present' if configured() else 'incomplete'))
            self.stdout.write('Upload gate '+('enabled' if can_send() else 'closed'))
            return 'Read only. No provider requests. Use preview for a local check or wizard for one reviewed batch.'
        interactive=action=='wizard'
        if interactive:
            self.prompt(db,o,target)
        actor,login_id=o.get('actor'),o.get('login_id')
        check(target==o.get('target') and actor and login_id,'target_and_both_identities_required')
        check(1<=o['hours']<=168,'invalid_hours')
        p=self.inputs(o)
        rubric=validate(db,p,target,actor,login_id)
        code=digest('review-plan-map-v2',target,actor,login_id,o['hours'],p,rubric)[:20]
        self.stdout.write(f"{target} | Quality Hub | login {login_id} | operator {actor} | {o['hours']} h")
        self.stdout.write(f'Media {p.sha[:16]} | {timecode(p.ms)} | {p.session or "general"}')
        if p.cuts:
            self.stdout.write(f'{p.rubric} ({rubric}) | human evidence only, no scoring')
        self.describe(p)
        self.stdout.write('Approval covers verified rights, aligned clocks, complete sentences, selected media, '
                          'viewer identity and the displayed link or upload actions.')
        if action=='plan':
            return 'Read only. Approval code '+code
        if interactive:
            confirm=input('Type SEND '+code+' to publish or STAGE '+code+' to prepare only: ').strip()
            check(confirm in ('SEND '+code,'STAGE '+code),'cancelled')
            action='publish' if confirm.startswith('SEND ') else 'stage'
        else:
            check(o.get('approve')==code,'plan_changed_or_not_approved')
        if p.cuts:
            check(configured(),'private_playback_setup_required')
        if p.full:
            from qms_api.quality_stream.reuse import libraries, require_map
            require_map(db)
            libraries(p.full_route)
        if action=='publish' and p.cuts:
            check(can_send(),'uploads_disabled')
            with closing(BunnyClient.from_env()) as client:
                client.collections()
        grants=stage(db,p,target,actor,login_id,o['hours'])
        for grant in grants:
            self.stdout.write(f'{grant.asset_id} | {COLLECTIONS[grant.route]} | approved')
        if action=='stage':
            return 'Prepared for your LMS account. No upload.'
        for grant in grants:
            if grant.kind=='clip':
                check(can_send(),'uploads_disabled')
            result=dispatch('submit',grant.asset.source_id,login_id)
            self.stdout.write(f'{COLLECTIONS[result.category]} | {result.state} | {result.id}')
            check(result.state in ('creating','processing','ready','linked'),'review_delivery_before_continuing')
        return 'Open Video clip library. Use Check status for pending items. No background jobs.'

    def inputs(self,o):
        return plan(o['filename'],o['kind'],o.get('started_at'),o['full'],o.get('vtt'),o['moment'],
               o.get('review'),o['rubric'])

    def describe(self,p):
        for c in p.cuts:
            self.stdout.write(f'{timecode(c.start)} - {timecode(c.end)} -> {COLLECTIONS[c.polarity]}')
        intent='REFERENCE ONLY' if p.session else 'LINK EXISTING / UPLOAD ONLY IF NEW AND ENABLED'
        self.stdout.write(intent+' -> '+COLLECTIONS[p.full_route] if p.full else 'FULL VIDEO EXCLUDED')
