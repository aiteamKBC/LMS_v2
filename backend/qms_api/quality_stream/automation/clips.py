"""Separate machine policy for opt-in processing. Never impersonate a reviewer."""
import hashlib
import os
from pathlib import Path
import re
import subprocess

from ..intake import check, inspect_media
from ..studio_media import binary, Cut, Plan, probe, run
from .. import local_feedback as ai

PROMPT=hashlib.sha256((ai.TASK+ai.GRAMMAR).encode()).hexdigest()
BLOCK=re.compile(r'\[(?:name|redacted)\]|@|https?:|\b\d{5,}\b|\b(?:password|address|medical|safeguarding|depression|confidential|diagnosis|suicide|abuse|disability|salary|payroll)\b',re.I)
RISK=re.compile(r'\b(?:maybe|perhaps|might|hypothetical|possibly|unsure|not sure|i suppose)\b',re.I)
POS=re.compile(r'\b(?:fixed|resolved|improved|easier|straightforward|useful|helpful|works now|working now|now works|coming (?:in|through) now|helped|much better|can now)\b',re.I)
NEG=re.compile(r"\b(?:not working|not helpful|confusing|missing|unable to|can['’]?t|cannot|never received|couldn['’]?t|doesn['’]?t work|won['’]?t (?:load|open|play)|broken|failed)\b",re.I)


def eligible(source,cues,report):
    check(report['task_sha256']==PROMPT and report['model_sha256']==ai.SHA and
          report['input_sha256']==source['tx'] and report['cue_count']==len(cues),'report_mismatch')
    check(not report['rejected'],'invalid_model_evidence')
    check(len(report['suggestions'])<=12,'too_many_candidates')
    cuts=[]
    hold=0
    for row in report['suggestions']:
        proposed=decide(cues,row)
        if proposed is None:
            hold+=1
        else:
            cuts.append(proposed)
    if any(b.start<a.end for a,b in zip(cuts,cuts[1:])):
        return [],hold+len(cuts)
    return cuts,hold


def decide(cues,row):
    if row['flags'] or row['topic'] not in ('platform','content','workplace','administration'):
        return
    a,b=row['first'],row['last']
    ids=row['evidence']
    check(ids and min(ids)==a and max(ids)==b and 0<=a<=b<len(cues)
          and all(cues[i]['speaker']=='Learner' for i in ids),'evidence_speaker')
    speech=' '.join(cues[i]['text'] for i in ids)
    if RISK.search(speech) or '?' in speech or not speech.endswith(('.', '!')) or speech.endswith('...'):
        return
    pos,neg=bool(POS.search(speech)),bool(NEG.search(speech))
    if re.search(r"\b(?:not|isn['’]?t|wasn['’]?t|never|hardly|no longer|doesn['’]?t)\b",speech,re.I):
        pos=False
    if pos==neg or ('positive' if pos else 'negative')!=row['polarity']:
        return
    # A short answer needs the preceding question/explanation, without crossing a different turn.
    if cues[b]['end']-cues[a]['start']<6000:
        if a==0 or cues[a-1]['speaker']!='Coach' or not 0<=cues[a]['start']-cues[a-1]['end']<=2000:
            return
        a-=1
    group=cues[a:b+1]
    start,end=group[0]['start'],group[-1]['end']
    if not 3000<=end-start<=44500 or any(not 0<=y['start']-x['end']<=2500 for x,y in zip(group,group[1:])):
        return
    if any(x['end']>start for x in cues[:a]) or any(x['start']<end for x in cues[b+1:]):
        return
    if any(x['speaker']=='Learner' and x['index'] not in ids for x in group):
        return
    text=' '.join(x['text'] for x in group)
    if len(text)>2400 or BLOCK.search(text) or '\x00' in text:
        return
    return Cut(start,end,row['polarity'],text)


def pause(path,at,ms):
    # Reject imprecise transcript clocks. Find an actual pause near each boundary.
    origin=max(at-750,0)
    length=min(1500,ms-origin)
    result=subprocess.run([binary('ffmpeg'),'-nostdin','-hide_banner','-loglevel','info',
           '-ss',f'{origin/1000:.3f}','-protocol_whitelist','file','-f','mov','-i',str(path),
           '-t',f'{length/1000:.3f}','-map','0:a:0','-af','asetpts=PTS-STARTPTS,silencedetect=noise=-38dB:d=0.16',
           '-vn','-f','null','-'],stdin=subprocess.DEVNULL,capture_output=True,check=True,timeout=50,
           env={k:v for k,v in os.environ.items() if k.upper() in ('PATH','SYSTEMROOT','WINDIR','TMP','TEMP','LANG')})
    pauses=[]
    pattern=r'silence_start: ([0-9.]+).*?silence_end: ([0-9.]+)'
    for x,y in re.findall(pattern,result.stderr.decode(errors='ignore'),re.S):
        lo=origin+round(float(x)*1000)+55
        hi=origin+round(float(y)*1000)-55
        if lo<=hi:
            pauses.append(max(lo,min(at,hi)))
    if not pauses or min(abs(t-at) for t in pauses)>220:
        return
    return min(pauses,key=lambda t:abs(at-t))


def render(source,original,cut,out,cues):
    with original.open('rb') as stream:
        ms=inspect_media(stream,original.stat().st_size)
        stream.seek(0)
        digest=hashlib.file_digest(stream,'sha256').hexdigest()
    check(abs(ms-source['duration'])<=500 and max(c['end'] for c in cues)<=ms,'media_clock')
    probe(original,ms)
    a=pause(original,cut.start,ms)
    b=pause(original,cut.end,ms)
    if a is None or b is None or not (0<a<b<ms and 3000<=b-a<=45000):
        return
    if any(c['end']>a for c in cues if c['end']<=cut.start) or any(c['start']<b for c in cues if c['start']>=cut.end):
        return
    # A common anonymisation treatment for changing Teams layouts. Voices remain identifiable.
    run('ffmpeg',['-nostdin','-n','-xerror','-protocol_whitelist','file','-ss',f'{a/1000:.3f}',
        '-f','mov','-i',str(original),'-t',f'{(b-a)/1000:.3f}','-map','0:v:0','-map','0:a:0',
        '-map_metadata','-1','-map_chapters','-1','-sn','-dn','-vf',
        'scale=20:12:flags=area,scale=1280:720:flags=bicubic,gblur=sigma=44,setsar=1',
        '-pix_fmt','yuv420p','-threads','1','-c:v','libx264','-preset','veryfast','-crf','22',
        '-c:a','aac','-b:a','96k','-movflags','+faststart','-f','mp4',str(out)],300)
    probe(out,b-a)
    with out.open('rb') as stream:
        checksum=hashlib.file_digest(stream,'sha256').hexdigest()
    check(checksum!=digest,'unexpected_full_file')
    p=Plan(original.name,digest,ms,'coaching_session',source['started'],source['tx'],
           (Cut(a,b,cut.polarity,cut.text),),False,'session-v1')
    return p,checksum
