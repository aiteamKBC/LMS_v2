"""Quote playback with the report and recording checked on every request."""
from datetime import datetime
import re

from django.http import JsonResponse

from . import media, sources
from .core import digest, require, webvtt
from .reports import TRANSCRIPT, authorised_rows, quotations, report_moments


def inventory():
    with sources.reader('sessions') as db:
        ids = [r['sid'] for r in authorised_rows(db)]
        if not ids:
            return
        for row in db.execute(sources.SESSION_SELECT+' where s.id=any(%s)',(ids,)).fetchall():
            yield sources.candidate('sessions',row)


def locate(quote,cues):
    """Locate a unique contiguous word sequence, retaining its enclosing VTT cues."""
    def words(value):
        return re.findall(r"\w+",value.casefold())
    target=words(quote)
    require(len(target)>=3,'quote_unmatched')
    tokens=[]
    positions=[]
    for i,cue in enumerate(cues):
        chunk=words(cue['text'])
        tokens.extend(chunk)
        positions.extend([i]*len(chunk))
    indices=[i for i,token in enumerate(tokens) if token==target[0] and tokens[i:i+len(target)]==target]
    require(len(indices)==1,'quote_unmatched')
    i=indices[0]
    a,b=positions[i],positions[i+len(target)-1]
    require(all(cues[k]['speaker']==cues[a]['speaker'] and cues[k]['start']-cues[k-1]['end']<=2000
                for k in range(a+1,b+1)),'quote_unmatched')
    return cues[a]['start'],cues[b]['end']


def timing(row,transcripts,quote_key):
    result=report_moments(row,transcripts)
    require(result['state']=='ready','recording_unverified')
    for moment in result['items']:
        if moment['quoteKey']==quote_key:
            return moment['start'],moment['end'],True
    for item in row['report']:
        for line,quote in quotations(item):
            if quote and digest('criterion',line,quote)==quote_key:
                return (*locate(quote,webvtt(transcripts[0]['content'])),False)
    require(False,'quote_unmatched')


def preview(actor,params,header,stream=False,*,coach_request=None,storage_action=None):
    key,quote=params.get('key',''),params.get('quote','')
    require(re.fullmatch('[0-9a-f]{64}',quote),'invalid_quote',400)
    with sources.reader('sessions') as db:
        row,=authorised_rows(db,key,playback=True)
        records=db.execute(sources.SESSION_SELECT+' where s.id=%s and s.meeting_id=%s',
                           (row['sid'],row['meeting_id'])).fetchall()
        require(len(records)==1,'recording_unverified')
        record=records[0]
        item=sources.candidate('sessions',record)
        require(item.state=='matched' and len(item.parts)==1,'recording_unverified')
        if coach_request is None:
            require(sources.grant_for(actor,item.key).original==item.original,'inaccessible',403)
        transcripts=db.execute(TRANSCRIPT,([row['meeting_id']],)).fetchall()
        start,end,is_moment=timing(row,transcripts,quote)
        recorded=record['recorded_at']
        if isinstance(recorded,str):
            recorded=datetime.fromisoformat(recorded)
        # No guessed alignment for a transcript that started on a different clock.
        require(int(recorded.timestamp())==int(datetime.fromisoformat(record['start']).timestamp()),
                'invalid_timing')
        require(0<=start<end<=item.parts[0].duration and end-start<=600000,'invalid_timing')
    if coach_request is not None:
        from .coach_preview import play
        return play(coach_request,row,record,item,start,end,stream,digest(actor,key,quote,item.version,start,end),
                    moment=is_moment,storage_action=storage_action)
    part=media.verify(item.parts[0])
    version=digest(key,quote,item.version,part.revision,start,end)
    require(sources.grant_for(actor,item.key).original==item.original,'inaccessible',403)
    if stream:
        require(params.get('version')==version,'source_changed')
        return media.stream(part,header)
    return JsonResponse(dict(version=version,start=start,end=end))
