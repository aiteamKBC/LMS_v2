"""A finite local task. No listener, cron daemon, public endpoints or migrations."""
from contextlib import contextmanager, closing
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
from uuid import UUID

from django.conf import settings
from django.db import connections
from django.core.management.base import CommandError

from ...management.commands.quality_local_ai import local_process
from .. import local_feedback as ai
from ..client import StreamError
from ..intake import check
from ..studio_media import binary
from . import clips, sources, graph_media, publish


def token(data):
    return sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def private(path,create=False):
    p=Path(path)
    root=p.parent
    check(p.is_absolute() and root!=root.parent and p.suffix=='.json' and
          p.resolve()==p and not p.is_symlink(),'use_absolute_private_json')
    for k in ['BASE_DIR','MEDIA_ROOT','STATIC_ROOT']:
        if getattr(settings,k,None):
            forbidden=Path(getattr(settings,k)).resolve()
            if k=='BASE_DIR' and forbidden.parent!=forbidden.parent.parent:
                forbidden=forbidden.parent
            check(root!=forbidden and forbidden not in root.parents,'outside_project_only')
    if create:
        root.mkdir(parents=True,exist_ok=True,mode=0o700)
    check(root.is_dir() and (os.name=='nt' or not root.stat().st_mode&0o077),'insecure_directory')
    return p


def load(path):
    path=private(path)
    check(path.is_file() and path.stat().st_size<=4096,'config_file')
    cfg=json.loads(path.read_text(encoding='utf-8-sig'))
    check(set(cfg)=={'version','target','since','collection','coach','mode','binding'} and cfg['version']==1,
          'unknown_config')
    check(str(UUID(cfg['collection']))==cfg['collection'] and 0<len(cfg['coach'])<=120 and
          datetime.fromisoformat(cfg['since']).tzinfo and cfg['mode'] in ('preview','deliver'),'invalid_config')
    if cfg['mode']=='deliver':
        expected=token([os.getenv('QUALITY_HUB_STUDIO_OWNER',''),cfg['target'],cfg['since'],cfg['collection'],cfg['coach'],clips.PROMPT])
        check(cfg['binding']==expected and
              os.getenv('QUALITY_HUB_AUTO_DELIVERY')=='true','delivery_not_enabled')
    return cfg


def prerequisites():
    # Verify local prerequisites without contacting Graph, Bunny or any other provider.
    binary('ffmpeg')
    binary('ffprobe')
    ai.verify_model(ai.model_home()/ai.NAME)
    graph_media._uuid('TENANT_ID')
    graph_media._uuid('CLIENT_ID')
    check(os.getenv('MICROSOFT_GRAPH_CLIENT_SECRET','').strip(),'graph_credentials')
    check(not getattr(settings,'INTEGRATIONS_TEST_MODE',True),'integration_test_mode')


def init(path,target,collection,coach,delivery):
    p=private(path,True)
    check(not p.exists() and target and coach and coach.strip() and collection,'new_config_and_scope_required')
    now=sources.clock(target)
    if delivery:
        check(os.getenv('QUALITY_HUB_AUTO_DELIVERY')=='true','delivery_not_enabled')
        publish.check_ready(target)
    cfg=dict(version=1,target=target,collection=str(UUID(collection)),coach=coach.strip(),
             since=now.isoformat(),mode='deliver' if delivery else 'preview',
             binding=token([os.getenv('QUALITY_HUB_STUDIO_OWNER',''),target,now.isoformat(),str(UUID(collection)),coach.strip(),clips.PROMPT]) if delivery else '')
    with p.open('x',encoding='utf-8') as f:
        json.dump(cfg,f,indent=2)
    return cfg


@contextmanager
def lock(directory):
    p=directory/'active.lock'
    check(not p.is_symlink(),'invalid_lock')
    with p.open('a+b') as f:
        if not p.stat().st_size:
            f.write(b'x')
            f.flush()
        f.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            raise StreamError('already_running') from None
        yield


def workdir(path,cfg):
    d=Path(path).parent/('quality-auto-'+token(cfg)[:20])
    check(d.resolve()==d and not d.is_symlink(),'unsafe_state')
    d.mkdir(mode=0o700,exist_ok=True)
    return d


def ledger(d):
    p=d/'runs.sqlite'
    check(not p.is_symlink() and p.resolve()==p,'unsafe_ledger')
    con=sqlite3.connect(p,timeout=2,isolation_level=None)
    con.row_factory=sqlite3.Row
    con.executescript("""
    CREATE TABLE IF NOT EXISTS jobs (
      video TEXT PRIMARY KEY, source TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'waiting',
      tries INTEGER DEFAULT 0, due INTEGER DEFAULT 0, rev TEXT, note TEXT, held INTEGER DEFAULT 0,
      edited INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS outputs (
      id TEXT PRIMARY KEY, video TEXT NOT NULL, category TEXT NOT NULL, state TEXT NOT NULL,
      checks INTEGER DEFAULT 0, created INTEGER NOT NULL,start_ms INTEGER NOT NULL,end_ms INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS page (id INTEGER PRIMARY KEY, cursor TEXT NOT NULL);
    INSERT OR IGNORE INTO page VALUES (1,'');
    """)
    return con


def discover(con,cfg):
    key=con.execute('SELECT cursor FROM page WHERE id=1').fetchone()[0]
    rows=sources.list_ready(cfg,key)
    for src,video in rows:
        con.execute('INSERT OR IGNORE INTO jobs(video,source) VALUES (?,?)',(str(UUID(video)),str(UUID(src))))
    con.execute('UPDATE page SET cursor=? WHERE id=1',(rows[-1][0] if len(rows)==100 else '',))
    return len(rows)


def guard(path,cfg):
    check(load(path)==cfg and not (path.parent/'PAUSE').exists(),'paused_or_changed')


def confirm(path,cfg,job,rev):
    guard(path,cfg)
    current=sources.get(cfg,job['source'],job['video'])
    check(current['rev']==rev,'changed_source')


def retry(con,job,code,force=False):
    tries=job['tries']+1
    held=force or tries>=5
    con.execute('UPDATE jobs SET status=?,note=?,tries=?,due=?,edited=? WHERE video=?',
         ('hold' if held else 'retry',code,tries,int(time.time()+min(6*3600,900*2**min(tries-1,5))),
          int(time.time()),job['video']))


def poll(con,path,cfg):
    if cfg['mode']!='deliver':
        return
    pending=con.execute("""SELECT o.id,o.checks,j.video,j.source,j.rev FROM outputs o
            JOIN jobs j ON j.video=o.video WHERE o.state='processing' ORDER BY checks,created LIMIT 8""").fetchall()
    for row in pending:
        try:
            pre=lambda:confirm(path,cfg,row,row['rev'])
            state=publish.refresh(cfg['target'],row['id'],pre)
        except Exception:
            state='processing'
        if (state not in ('ready','processing') or (state=='processing' and row['checks']>=47)):
            state='hold'
        con.execute('UPDATE outputs SET state=?,checks=checks+1 WHERE id=?',(state,row['id']))


def process(con,d,path,cfg,job,*,checkpoint=None):
    source=sources.get(cfg,job['source'],job['video'])
    def pre():
        if checkpoint:
            checkpoint(False)
        confirm(path,cfg,job,source['rev'])
    if job['rev']:
        check(source['rev']==job['rev'],'changed_source')
    con.execute('UPDATE jobs SET rev=? WHERE video=?',(source['rev'],job['video']))
    learner,cues=sources.roles(source,cfg['coach'])
    connections['default'].close()
    report=local_process(ai.model_home(),source['data'],learner,cfg['coach'],4)
    cuts,held=clips.eligible(source,cues,report)
    check(len(cuts)<=4,'per_recording_cap')
    count=0
    if cuts:
        pre()
        if cfg['mode']=='deliver':
            publish.check_ready(cfg['target'])
        with tempfile.TemporaryDirectory(dir=d,prefix='media-') as tmp:
            file=Path(tmp)/'original.mp4'
            check(shutil.disk_usage(d).free>source['graph']['size']+512*1024**2,'low_disk')
            graph_media.fetch(source['graph'],file)
            pre()
            for n,cut in enumerate(cuts):
                dest=Path(tmp)/f'clip{n}.mp4'
                result=clips.render(source,file,cut,dest,cues)
                if result is None:
                    held+=1
                    continue
                p,checksum=result
                pre()
                if cfg['mode']=='preview':
                    uid=token([source['rev'],cut.polarity,cut.start,cut.end])
                    target=d/('preview-'+uid+'.mp4')
                    check(not target.is_symlink(),'invalid_output')
                    os.replace(dest,target)
                    state='preview'
                else:
                    budget=con.execute('SELECT count(*) FROM outputs WHERE created>=?',(int(time.time())-86400,)).fetchone()[0]
                    check(budget<12,'rolling_daily_cap')
                    con.execute("UPDATE jobs SET status='sending' WHERE video=?",(job['video'],))
                    if checkpoint:
                        # Save the same deterministic clip id that Studio will reserve.
                        # If interrupted after upload, only a receipt GET may follow.
                        expected=publish.receipt_id(p)
                        con.execute('INSERT INTO outputs(id,video,category,state,created,start_ms,end_ms) VALUES (?,?,?,?,?,?,?)',
                                    (expected,job['video'],cut.polarity,'reconcile',int(time.time()),p.cuts[0].start,p.cuts[0].end))
                        checkpoint(True)
                    uid,state=publish.send(cfg['target'],p,dest,checksum,clips.PROMPT,pre)
                    if state not in ('processing','ready'):
                        state='hold'
                        held+=1
                    if checkpoint:
                        check(uid==expected,'unexpected_receipt')
                        con.execute('UPDATE outputs SET state=? WHERE id=?',(state,uid))
                        checkpoint(True)
                con.execute('INSERT OR IGNORE INTO outputs(id,video,category,state,created,start_ms,end_ms) VALUES (?,?,?,?,?,?,?)',
                            (uid,job['video'],cut.polarity,state,int(time.time()),p.cuts[0].start,p.cuts[0].end))
                count+=1
    status='hold' if held else ('handled' if count else 'no_moments')
    con.execute('UPDATE jobs SET status=?,held=?,note=?,edited=? WHERE video=?',
            (status,held,'ambiguous_or_unaligned' if held else '',int(time.time()),job['video']))


def summary(con):
    return {'jobs':dict(con.execute('SELECT status,count(*) FROM jobs GROUP BY status')),
            'outputs':dict(con.execute('SELECT state,count(*) FROM outputs GROUP BY state')),
            'held': [dict(r) for r in con.execute("""SELECT source,note,held FROM jobs
                       WHERE status IN ('hold','retry') ORDER BY edited DESC LIMIT 12""")],
            'recent': [dict(r) for r in con.execute('SELECT id,category,state,start_ms,end_ms FROM outputs ORDER BY rowid DESC LIMIT 10')],
            'pending_review': [r[0] for r in con.execute("SELECT id FROM outputs WHERE state='hold' LIMIT 12")]}


def run(path,status_only=False):
    path=private(path)
    cfg=load(path)
    d=workdir(path,cfg)
    with lock(d), closing(ledger(d)) as con:
        if status_only:
            return dict(summary(con),folder=str(d),mode=cfg['mode'])
        guard(path,cfg)
        for old in d.iterdir():
            if old.is_symlink(): continue
            if re.fullmatch('media-[a-zA-Z0-9_]{8}',old.name) and old.is_dir():
                shutil.rmtree(old)
            if re.fullmatch(r'preview-[0-9a-f]{64}\.mp4',old.name) and old.stat().st_mtime<time.time()-7*86400:
                old.unlink()
                con.execute("UPDATE outputs SET state='expired' WHERE id=?",(old.stem[8:],))
        con.execute("UPDATE jobs SET status='hold', note='interrupted_send' WHERE status='sending'")
        if getattr(settings,'INTEGRATIONS_TEST_MODE',True):
            raise StreamError('integration_test_mode')
        discover(con,cfg)
        poll(con,path,cfg)
        job=con.execute("""SELECT * FROM jobs WHERE status IN ('waiting','retry')
                           AND due<=? ORDER BY rowid LIMIT 1""",(int(time.time()),)).fetchone()
        if job:
            try:
                process(con,d,path,cfg,job)
            except Exception as exc:
                state=con.execute('SELECT status FROM jobs WHERE video=?',(job['video'],)).fetchone()[0]
                # Never retry ambiguous external writes. Keep raw messages, URLs and names out of logs.
                code=str(exc) if isinstance(exc,(StreamError,ai.Refuse,graph_media.GraphError,CommandError)) else type(exc).__name__
                code=code if re.fullmatch('[a-zA-Z0-9_]{1,65}',code) else 'processing_error'
                retry(con,job,code,state=='sending' or code in ('changed_source','speaker_ambiguity','clock_mismatch','graph_revision_mismatch'))
        return summary(con)
