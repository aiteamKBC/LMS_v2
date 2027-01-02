"""Private, reviewed, single-clock MP4 and WebVTT inputs. No downloads or remote inference."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from ..video.core import Blocked, webvtt
from ..video.moments import phrase_kind
from .client import StreamError
from .intake import check, content, private_root, safe_file

TYPES = {'live':'live_session', 'live_session':'live_session',
         'mcm':'monthly_coaching', 'monthly_coaching':'monthly_coaching',
         'pr':'progress_review', 'progress_review':'progress_review',
         'coaching':'coaching_session', 'coaching_session':'coaching_session'}
POSITIVE = {'explicit_praise', 'learner_impact', 'positive_practice'}
PROFILE = 'reviewed_h264_v1'


@dataclass(frozen=True)
class Cut:
    start: int
    end: int
    polarity: str
    text: str


@dataclass(frozen=True)
class Plan:
    filename: str
    sha: str
    ms: int
    session: str
    started: datetime | None
    transcript: str
    cuts: tuple[Cut, ...]
    full: bool
    rubric: str

    @property
    def full_route(self):
        return 'general' if not self.session else 'live' if self.session=='live_session' else 'coaching'


def local_bytes(name, suffix, limit):
    check(isinstance(name,str) and name.lower().endswith(suffix)
          and not any(x in name for x in ('/',chr(92),':')) and Path(name).name==name,'invalid_filename')
    p=private_root()/name
    st=safe_file(p,limit)
    with p.open('rb') as f:
        check(os.path.samestat(st,os.fstat(f.fileno())), 'source_changed')
        data=f.read(limit+1)
        check(len(data)==st.st_size,'source_changed')
        return data


def suggestion(words):
    """Local candidate only. A review and the exact plan approval are still required."""
    text=' '.join(words.casefold().replace('’',"'").split())
    if not text.endswith(('.', '!', '。')) or re.search(
            r"\b(?:if|but|would|might|could|example|said|says|however|hypothetically)\b|[?؟]",text):
        return None
    good=phrase_kind(text) or re.search(r'(?:استفدت جدا|شرح ممتاز|الجلسة مفيدة جدا)',text)
    bad=re.search(r"\b(?:i (?:did not|didn't|never) (?:get|receive) (?:any )?(?:support|feedback)"
                  r"|(?:the |this )?(?:session|feedback|explanation|support) (?:was not|wasn't) (?:helpful|useful)"
                  r"|i (?:was|am) (?:very )?disappointed (?:by|with) (?:the |this )?(?:session|feedback|support))\b"
                  r"|(?:ما استفدتش من الجلسة|لم أتلق أي دعم|الشرح مش واضح)",text)
    if bool(good)==bool(bad):
        return None
    return 'positive' if good else 'negative'


def reviewed(items, cues, ms):
    """Accept only explicit decisions and contiguous complete cues, zero based."""
    check(isinstance(items,list) and 1<=len(items)<=50,'expected_1_to_50_moments')
    cuts=[]
    for item in items:
        check(isinstance(item,dict) and set(item)<=
              {'polarity','kind','first','last','approved','sentence_complete'}
              and item.get('approved') is True and item.get('sentence_complete') is True,
              'review_required')
        first,last=item.get('first'),item.get('last')
        check(type(first) is int and type(last) is int and 0<=first<=last<len(cues),'invalid_cues')
        kind=item.get('kind')
        polarity=item.get('polarity')
        if kind is not None:
            check(isinstance(kind,str) and kind in POSITIVE and polarity in (None,'positive'),
                  'ambiguous_review')
            polarity='positive'
        check(polarity in ('positive','negative'),'unknown_polarity')
        group=cues[first:last+1]
        a,b=group[0]['start'],group[-1]['end']
        check(0<=a<b<=ms and 1000<=b-a<=45000 and (a>0 or b<ms),'invalid_cut_range')
        check(all(0<=right['start']-left['end']<=2500 for left,right in zip(group,group[1:]))
              and all(c['end']<=a for c in cues[:first])
              and all(c['start']>=b for c in cues[last+1:]),'overlap_or_gap')
        text=' '.join(c['text'].strip() for c in group)
        check(0<len(text)<=12000 and '\x00' not in text,'invalid_text')
        check(all(b<=cut.start or a>=cut.end for cut in cuts),'overlapping_decisions')
        cuts.append(Cut(a,b,polarity,text))
    return tuple(sorted(cuts,key=lambda x:x.start))


def transcript(name, ms):
    data=local_bytes(name,'.vtt',8*1024*1024)
    try:
        cues=webvtt(data.decode('utf-8-sig'))
    except (Blocked, ValueError, ArithmeticError, IndexError, KeyError):
        raise StreamError('invalid_webvtt') from None
    check(len(cues)<=60000 and all(c['end']<=ms for c in cues),'transcript_clock_mismatch')
    return sha256(data).hexdigest(),cues


def plan(filename, kind, started, full, vtt=None, selections=(), review=None, rubric='session-v1'):
    sha,ms=content(filename)
    if kind=='general':
        check(full and not any((started,vtt,selections,review)), 'general_is_standalone_only')
        return Plan(filename,sha,ms,'',None,'',(),True,'')
    check(kind in TYPES and started,'session_details_required')
    when=datetime.fromisoformat(started.replace('Z','+00:00'))
    check(when.tzinfo is not None and when<=datetime.now(timezone.utc),'absolute_session_time_required')
    check(full or selections or review,'select_clips_or_explicit_full_export')
    check(bool(vtt)==bool(selections or review) and not (selections and review),'check_review_source')
    tx,cuts='',()
    if vtt:
        tx,cues=transcript(vtt,ms)
        if review:
            obj=json.loads(local_bytes(review,'.json',256*1024).decode('utf-8-sig'))
            check(isinstance(obj,dict) and set(obj)=={'media_sha256','transcript_sha256','moments'}
                  and obj['media_sha256']==sha and obj['transcript_sha256']==tx,'wrong_review_revision')
            items=obj['moments']
        else:
            items=[]
            for label in selections:
                m=re.fullmatch(r'(positive|negative|auto):([0-9]{1,6})-([0-9]{1,6})',label)
                check(m,'use_positive_or_negative_colon_first-last')
                polarity=m[1]
                if polarity=='auto':
                    a,b=int(m[2]),int(m[3])
                    check(0<=a<=b<len(cues),'invalid_cues')
                    polarity=suggestion(' '.join(c['text'] for c in cues[a:b+1]))
                    check(polarity,'manual_review_required')
                items.append(dict(first=int(m[2]),last=int(m[3]),polarity=polarity,
                                  approved=True,sentence_complete=True))
        cuts=reviewed(items,cues,ms)
    return Plan(filename,sha,ms,TYPES[kind],when.astimezone(timezone.utc),tx,cuts,full,
                rubric if cuts else '')


def binary(name):
    configured=os.environ.get('QUALITY_HUB_'+name.upper()+'_PATH') or os.environ.get('QH_'+name.upper())
    if configured and configured not in (name,name+'.exe'):
        check(Path(configured).is_absolute(),'absolute_tool_path_required')
    path=shutil.which(configured or name)
    check(path and Path(path).is_absolute(),name+'_required')
    return path


def run(name, args, timeout):
    # No shell, media playlists, inherited tokens, interactive prompts or network protocols.
    env={k:v for k,v in os.environ.items()
         if k.upper() in ('SYSTEMROOT','WINDIR','PATH','TEMP','TMP','TMPDIR','LANG')}
    try:
        result=subprocess.run([binary(name),'-v','error',*args],stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,check=True,timeout=timeout)
    except (subprocess.SubprocessError,OSError):
        raise StreamError(name+'_failed') from None
    return result.stdout


def probe(path, ms):
    info=json.loads(run('ffprobe',['-protocol_whitelist','file','-f','mov',
        '-show_entries','stream=codec_type,start_time,duration:format=duration',
        '-of','json',str(path)],45))
    video=[s for s in info['streams'] if s['codec_type']=='video']
    check(len(video)==1 and abs(float(video[0]['start_time']))<=0.1 and
          abs(float(video[0]['duration'])*1000-ms)<=250 and
          abs(float(info['format']['duration'])*1000-ms)<=250,'ambiguous_media_clock')


def render(p, tmp):
    """Snapshot once. Output files are never substituted with the parent."""
    src=Path(tmp)/'input.mp4'
    with src.open('xb') as f:
        check(content(p.filename,f)==(p.sha,p.ms),'source_changed')
    probe(src,p.ms)
    outputs=[]
    for i,c in enumerate(p.cuts):
        output=Path(tmp)/f'{i}.mp4'
        run('ffmpeg',['-nostdin','-n','-xerror','-protocol_whitelist','file',
            '-ss',f'{c.start/1000:.3f}','-f','mov','-i',str(src),
            '-t',f'{(c.end-c.start)/1000:.3f}','-map','0:v:0','-map','0:a:0?',
            '-map_metadata','-1','-map_chapters','-1','-sn','-dn',
            '-c:v','libx264','-threads','1','-fflags','+bitexact','-flags:v','+bitexact','-flags:a','+bitexact','-preset','veryfast','-crf','22',
            '-pix_fmt','yuv420p','-c:a','aac','-b:a','128k','-movflags','+faststart',
            '-f','mp4',str(output)],240)
        probe(output,c.end-c.start)
        outsha=sha256()
        with output.open('rb') as f:
            while data:=f.read(1024*1024):
                outsha.update(data)
        checksum=outsha.hexdigest()
        check(checksum!=p.sha,'invalid_clip')
        outputs.append((output,checksum))
    check(len({x[1] for x in outputs})==len(outputs),'duplicate_clips')
    return outputs


def prepare_media(p):
    root=private_root()
    prepared=[]
    if p.cuts:
        with TemporaryDirectory(dir=root) as tmp:
            for output,checksum in render(p,tmp):
                name='qh-'+checksum+'.mp4'
                dest=root/name
                try:
                    with dest.open('xb') as dst, output.open('rb') as src:
                        shutil.copyfileobj(src,dst)
                except FileExistsError:
                    pass
                check(content(name)[0]==checksum,'output_changed')
                prepared.append((name,checksum))
    else:
        check(content(p.filename)==(p.sha,p.ms),'source_changed')
        probe(root/p.filename,p.ms)
    if p.full:
        prepared.append((p.filename,p.sha))
    return prepared
