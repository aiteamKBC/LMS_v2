"""Supplementary suggestions only. Scoring and provider invocation remain in the pilots."""
from datetime import date
import re
from zoneinfo import ZoneInfo

from django.apps import apps
from django.conf import settings

from .core import Blocked, digest, stamp, webvtt
from .practices import classify, normal

START_DAY = date(2026,12,23)
PR_MCM_START_DAY = date(2026,12,14)
VERSION = 'moments-v1'
KINDS = ('learner_impact','explicit_praise')
GUIDANCE = """
Separately identify positiveMoments from the same transcript, independently of the quality scores.
Use learner_impact for a specific demonstrated benefit to the learner, such as applying a new skill,
or explicit_praise for clear spoken praise. A good score, polite thanks, planned benefit, generic
acknowledgement or a quotation of somebody else's hypothetical example does not qualify.
Return the smallest self-contained passage using first and last transcript cue IDs, inclusive.
Do not cite a form, coursework, agenda or attendance. Do not quote anyone or invent times.
Return an empty array when there is no clear example. These are private suggestions only."""


def enabled(start, *, kind=None):
    since = PR_MCM_START_DAY if kind in ('PR', 'MCM') else START_DAY
    return (apps.is_installed('qms_api.video') and getattr(start,'tzinfo',None) is not None and
            start.astimezone(ZoneInfo('Europe/London')).date()>=since)


def extend(schema,lecture=False):
    ref = {'type':'integer' if lecture else 'string'}
    fields = dict(kind={'type':'string','enum':list(KINDS)},first=ref,last=ref)
    schema['properties']['positiveMoments'] = dict(type='array',items=dict(
        type='object',properties=fields,required=list(fields),additionalProperties=False))
    schema['required'].append('positiveMoments')


def signature(day,kind,cues):
    return digest(VERSION,str(day),kind,[(c['start'],c['end'],' '.join(c['text'].split())) for c in cues])


def evidence(ctx):
    return [dict(index=e['id'],start=stamp(e['timestamp']),end=stamp(e['end']),text=e['text'])
            for e in ctx['evidence'] if re.fullmatch('C[0-9]+',e['id'])]


def extract(proposed,cues,day,kind):
    """Resolve IDs on the original clock. A bad optional suggestion cannot fail an assessment."""
    index = {c['index']:i for i,c in enumerate(cues)}
    saved,seen = [],set()
    rejected = 0
    for x in proposed if isinstance(proposed,list) else [None]:
        if (not isinstance(x,dict) or set(x)!={'kind','first','last'} or x['kind'] not in KINDS or
                any(type(x[k]) not in (int,str) or x[k] not in index for k in ('first','last'))):
            rejected+=1
            continue
        a,b = index[x['first']],index[x['last']]
        start,end = cues[a]['start'],cues[b]['end']
        if (a>b or not 0<end-start<=600000 or start<0 or
                any(not c['text'].strip() or not start<=c['start']<c['end']<=end for c in cues[a:b+1])):
            rejected+=1
            continue
        if (start,end) not in seen:
            saved.append(dict(kind=x['kind'],start=start,end=end,first=a,last=b))
            seen.add((start,end))
    return dict(version=VERSION,transcript=signature(day,kind,cues),items=saved,invalid=rejected)


def attach(result,proposed,ctx,kind):
    try:
        result['positiveMoments']=extract(proposed,evidence(ctx),ctx['momentDay'],kind)
    except (Blocked,KeyError,TypeError,ValueError):
        result['positiveMoments']=dict(version=VERSION,items=[],invalid=1)


def phrase_kind(words):
    words=' '.join(words.casefold().replace('’',"'").split())
    if re.search(r"\b(not|never|no|didn't|don't|would|if|isn't|wasn't|couldn't|can't|but|hasn't|haven't|hardly|wasn't|might|could|won't)\b|\?",words):
        return None
    if re.search(
        r"\b(i can now (apply|use|explain|do|complete|calculate|manage|build|deliver)"
        r"|i('ve| have) (applied|used) .+ at work"
        r"|helped me (to )?(understand|apply|learn|improve|develop|become)"
        r"|i('m| am| feel) (now |so |much |a lot )*more confident (in|with|about|doing|using|when)"
        r"|i now understand (how|why|what))\b",words):
        return KINDS[0]
    if re.search(
        r"\b((excellent|brilliant|fantastic|outstanding) (work|session|teaching|support|feedback|explanation|progress|job)"
        r"|(really|very) (helpful|useful) (session|feedback|explanation|support)"
        r"|(that|this|it|you|your (feedback|support))('s| was| is| has been| have been|'ve been) (really|very) (helpful|useful)"
        r"|you('ve done| did| have done| are doing|'re doing) (an? )?(excellent|great|fantastic|brilliant) job"
        r"|well done (on|for|with)|you('ve made| have made| are making|'re making) (really )?(great|excellent|fantastic) progress)\b",words):
        return KINDS[1]
    return None


MAX_PAUSE_MS = 3000
_SENTENCE_END = re.compile(r"""(?:[!?؟。！？]|(?<!\.)\.)["'’”)\]]*$""")


def _complete_passages(cues):
    """Keep whole captions on their original clock, including short pauses."""
    i = 0
    while i < len(cues):
        first = last = cues[i]
        speaker = normal(first['speaker'])
        i += 1
        pieces = [first['text'].strip()]
        while not _SENTENCE_END.search(pieces[-1]):
            if i == len(cues):
                return
            nxt = cues[i]
            if (normal(nxt['speaker']) != speaker
                    or not 0 <= nxt['start'] - last['end'] <= MAX_PAUSE_MS):
                break
            pieces.append(nxt['text'].strip())
            last = nxt
            i += 1
        else:
            # Consume the entire unfinished run even if it is too long. Its
            # trailing words must not become a separate, misleading quote.
            if speaker and last['end'] - first['start'] <= 45000:
                quote = ' '.join(pieces)
                if len(quote) <= 600:
                    yield first, last['end'], quote


def passages(content,learner):
    """Only short, timed excerpts. Do not attribute staff experiences to the learner."""
    cues=webvtt(content)
    found=[]
    for cue,end,quote in _complete_passages(cues):
        i=cue['index']
        speaker=normal(cue['speaker'])
        # A negation split at a caption boundary can invert the meaning.
        if i and normal(cues[i-1]['speaker'])==speaker and cue['start']-cues[i-1]['end']<2000:
            if re.search(r"\b(not|never|no|wasn't|isn't|didn't|wouldn't|for example|they said|the customer said)( really| very| an?)?[:,]?$",
                         normal(cues[i-1]['text'])):
                continue
        is_learner=speaker==normal(learner)
        kind,categories=classify(quote,is_learner,phrase_kind)
        if not kind:
            continue
        if found and cue['start']==found[-1]['start'] and end==found[-1]['end']:
            continue
        found.append(dict(kind=kind,categories=categories,start=cue['start'],end=end,speaker=cue['speaker'],quote=quote))
    return found


def suggestions(item):
    """Never infer a session from a name or a similar quote. Return evidence from this text only."""
    if not item.cues:
        return []
    from qms_api.models import HubAnalysis
    kind = item.category
    key = signature(item.day,kind,item.cues)
    selections = []
    if not settings.VIDEO_STANDALONE:
        records = HubAnalysis.objects.filter(status='completed',result__positiveMoments__transcript=key)
        if kind=='live':
            records=records.filter(session_id__startswith='lecture:')
        else:
            records=records.filter(session_id=item.session)
        matches = list(records.values_list('result__positiveMoments',flat=True)[:2])
        if len(matches)==1:
            selections = matches[0]['items']
            if not selections:
                return []
    if not selections:
        # Manual sessions can still offer a conservative local phrase match. Never assign a rating.
        for i,c in enumerate(item.cues):
            matched=phrase_kind(c['text'])
            if matched:
                selections.append(dict(kind=matched,first=i,last=i,local=True))
    found=[]
    for x in selections:
        a,b = x['first'],x['last']
        if 0<=a<=b<len(item.cues):
            first,last=item.cues[a],item.cues[b]
            found.append(dict(kind=x['kind'],start=first['start'],end=last['end'],
                              first=first['index'],last=last['index'],local=x.get('local',False)))
    return found
