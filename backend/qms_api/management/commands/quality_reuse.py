"""Link a Bunny source by ID, never copy media, change a library or grant external rights."""
from datetime import datetime,timezone
import os
import sys
from uuid import UUID

from django.core.management.base import BaseCommand,CommandError
from django.db import DatabaseError
import psycopg

from qms_api.quality_stream.client import COLLECTIONS, StreamError
from qms_api.quality_stream.intake import check,content,verify_database
from qms_api.quality_stream.reuse import (
    CURRICULUM,DEFAULT_SOURCES,browse_subjects,browse_sessions,describe,subject,
    PREFIX,checksum,find_source,libraries,require_map,save,source_for,verified_source,
)
from qms_api.quality_stream.schema import SafetyError
from qms_api.quality_stream.studio_media import Plan,TYPES
from qms_api.quality_stream.studio_registry import register,validate
from qms_api.quality_stream.studio_views import connection
from qms_api.video.core import digest


class Command(BaseCommand):
    requires_system_checks=[]
    help='Inspect source settings, find a recording or link a verified original for one staff login.'

    def add_arguments(self,parser):
        parser.add_argument('action',nargs='?',default='status',
                            choices=['status','subjects','sessions','find','wizard','plan','link','revoke'])
        parser.add_argument('--subject',help='Exact collection name. Defaults to Curriculum library.')
        parser.add_argument('--collection',type=UUID,help='Use the exact collection GUID in case of duplicate names.')
        parser.add_argument('--filename')
        parser.add_argument('--sha256')
        parser.add_argument('--kind',choices=['general',*TYPES])
        parser.add_argument('--source-library',type=int)
        parser.add_argument('--video',type=UUID)
        parser.add_argument('--started-at')
        parser.add_argument('--login-id',type=int)
        parser.add_argument('--actor',type=UUID)
        parser.add_argument('--target')
        parser.add_argument('--approve')

    def handle(self,action,**o):
        try:
            return self.execute_link(action,o)
        except (StreamError,SafetyError) as exc:
            raise CommandError(str(exc)) from None
        except (EOFError,KeyboardInterrupt,DatabaseError,psycopg.Error,OSError,ValueError,
                TypeError,OverflowError,KeyError):
            raise CommandError('Check input, permissions and mapping status. Never paste keys.') from None

    def browse(self,action,o):
        number=CURRICULUM if o['source_library'] is None else o['source_library']
        lib=source_for(number)
        check(not (o['subject'] and o['collection']),'provide_subject_or_collection')
        if action=='subjects':
            check(not o['collection'],'use_sessions_for_a_collection')
            needle=(o.get('subject') or '').strip().casefold()
            rows=sorted((name,uid) for name,uid in browse_subjects(lib) if needle in name.casefold())
            for name,uid in rows:
                self.stdout.write(f'{name} | {uid}')
            return f'{lib.name} ({number}) | {len(rows)} collections | read only'
        uid=o['collection']
        if not uid:
            check(o['subject'] and o['subject'].strip(),'provide_subject_or_collection')
            needle=' '.join(o['subject'].split()).casefold()
            matches=[key for name,key in browse_subjects(lib) if name.casefold()==needle]
            check(len(matches)==1,'subject_missing_or_ambiguous_use_collection_guid')
            uid=matches[0]
        name=subject(lib,uid)
        check(not o['subject'] or name.casefold()==needle,'source_changed')
        self.stdout.write(f'{lib.name} ({number}) / {name} | {uid}')
        rows=browse_sessions(lib,uid)
        for n,title,video,ready in rows:
            order=f'Session {n}' if n else 'Unnumbered'
            state='ready' if ready else 'not ready'
            self.stdout.write(f'{order} | {title or "(untitled)"} | {video} | {state}')
        return f'{len(rows)} candidates. Check title and GUID. No links or uploads.'

    def execute_link(self,action,o):
        if action in ('subjects','sessions'):
            return self.browse(action,o)
        check(not o.get('subject') and not o.get('collection'),'browse_options_only')
        if action=='status':
            if os.getenv(PREFIX+'SOURCES',DEFAULT_SOURCES).strip() in ('','off'):
                return 'Source lookup is not configured. Whole session uploads are blocked.'
            for lib in libraries(''):
                try:
                    lib.read_key()
                    lib.signing_key()
                    state='settings present'
                except StreamError as exc:
                    state=str(exc)
                self.stdout.write(f'{lib.name} ({lib.number}) | {state}')
            return 'Configuration only. No network or database checks.'
        if action=='find':
            check(bool(o['filename'])!=bool(o['sha256']),'provide_filename_or_sha256')
            sha=content(o['filename'])[0] if o['filename'] else checksum(o['sha256'])
            check(sha,'invalid_sha256')
            kind=TYPES.get(o['kind'])
            route='live' if kind=='live_session' else 'coaching' if kind else 'general'
            hit=find_source(route,sha)
            if not hit:
                return 'No exact match in configured sources. No write.'
            lib,video,_=hit
            return f'Exact source | {lib.name} ({lib.number}) | {video} | read only'
        db=connection()
        target=verify_database(db)
        require_map(db)
        if action=='revoke':
            check(o['video'] and o['source_library'] and o['login_id'] and o['target']==target
                  and o['approve']=='REVOKE@'+str(o['video']),'exact_revocation_scope_required')
            result=db.execute("""UPDATE quality_hub.quality_video_source_map SET state='revoked'
                WHERE library_id=%s AND video_id=%s AND login_id=%s AND state<>'revoked'""",
                (o['source_library'],o['video'],o['login_id']))
            return f'{result.rowcount} mapping(s) revoked. Original untouched.'
        interactive=action=='wizard'
        if interactive:
            check(sys.stdin.isatty(),'interactive_terminal_required')
            self.stdout.write('Available libraries: '+', '.join(
                f'{l.name} ({l.number})' for l in libraries('')))
            o['source_library']=int(input('Source library number: ').strip())
            o['video']=UUID(input('Source Bunny video GUID: ').strip())
            o['kind']=input('Whole video type (live / pr / mcm / coaching / general): ').strip().lower()
            o['started_at']=None if o['kind']=='general' else input('Session start with UTC offset: ').strip()
            o['login_id']=int(input('Your own LMS login ID shown in Video clip library: ').strip())
            staff=db.execute("""SELECT id,username FROM quality_hub.quality_user
                WHERE is_active AND (is_staff OR is_superuser) LIMIT 2""").fetchall()
            if len(staff)==1:
                actor,name=staff[0]
                check(name and name.isprintable() and
                      input(f'Act as {name} on {target}? Type YES: ').strip()=='YES','cancelled')
                o['actor']=actor
            else:
                o['actor']=UUID(input('Your authorised Quality Hub staff UUID: ').strip())
            o['target']=target
        actor,login=o['actor'],o['login_id']
        kind,video=o['kind'],o['video']
        check(o['target']==target and actor and login and video and
              (kind in TYPES or kind=='general'),'missing_scope_or_wrong_target')
        lib=source_for(o['source_library'])
        when=None
        if kind!='general':
            check(o['started_at'],'session_start_required')
            when=datetime.fromisoformat(o['started_at'].replace('Z','+00:00'))
            check(when.tzinfo and when<=datetime.now(timezone.utc),'absolute_session_time_required')
            when=when.astimezone(timezone.utc)
        item=verified_source(lib,video)
        sha=checksum(item['originalHash'])
        seconds=item.get('length')
        check(type(seconds) is int and 0<seconds<864000,'missing_duration')
        p=Plan(f'link:{lib.number}/{video}',sha,seconds*1000,TYPES.get(kind,''),when,'',(),True,'')
        validate(db,p,target,actor,login)
        location=describe(lib,item)
        code=digest('external-link-v2',actor,login,target,p,lib.name,location)[:20]
        coll,name,title=location
        self.stdout.write(f'{name or "(no collection)"} / {title or "(untitled)"} | {coll or "-"}')
        self.stdout.write(f'{lib.name} / {video} | {seconds}s | {sha[:16]}')
        self.stdout.write(f'Link only | {COLLECTIONS[p.full_route]} | {target} | LMS ID {login}')
        if not lib.playable():
            self.stdout.write('Playback is locked until private source signing is configured.')
        if action=='plan':
            return 'Read only. Approval code '+code
        if interactive:
            check(input(f'Confirm viewer rights and database mapping. Type LINK {code}: '
                 ).strip()=='LINK '+code,'cancelled')
        else:
            check(o.get('approve')==code,'link_plan_changed_or_not_approved')
        item=verified_source(lib,video,p.sha)
        check(item.get('length')==seconds and describe(lib,item)==location and
              verify_database(db)==target,'source_changed')
        with db.transaction():
            db.execute("SET LOCAL lock_timeout='2s'")
            db.execute("SET LOCAL statement_timeout='10s'")
            db.execute('SET LOCAL search_path=pg_catalog')
            asset,=register(db,p,actor)
            result=save(db,asset,actor,login,p.sha,p.ms,p.full_route,lib,video,item,location)
        return f'{result.id} | linked to {lib.name} ({lib.number}) / {video} | no copy'
