"""Canonical transcript clock is integer milliseconds. Media parts have separate origins."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import html
import json
import re


class Blocked(Exception):
    def __init__(self, code='unverified', status=409):
        self.code, self.status = code, status
        super().__init__(code)


def require(value, code='unverified', status=409):
    if not value:
        raise Blocked(code, status)


def digest(*items):
    return sha256(json.dumps(items, sort_keys=True, default=str, separators=(',', ':')).encode()).hexdigest()


def ms(value):
    try:
        n = Decimal(str(value))
        require(n.is_finite() and 0 <= n <= 864000, 'invalid_timing')
        return int((n * 1000).to_integral_value())
    except (InvalidOperation, ValueError):
        raise Blocked('invalid_timing') from None


def stamp(s):
    m = re.fullmatch(r'(?:(\d{2,3}):)?([0-5]\d):([0-5]\d)\.(\d{3})', s)
    require(m, 'invalid_timing')
    h, minutes, sec, milli = (int(v or 0) for v in m.groups())
    return ((h * 60 + minutes) * 60 + sec) * 1000 + milli


def timecode(n):
    return f'{n//3600000:02}:{n//60000%60:02}:{n//1000%60:02}.{n%1000:03}'


def valid_cues(cues):
    require(cues, 'missing_captions')
    prev, idx = -1, -1
    for c in cues:
        require(all(type(c[k]) is int for k in ('index','start','end')) and c['index'] > idx and
                prev <= c['start'] < c['end'] and c['start'] >= 0 and c['text'].strip(), 'invalid_timing')
        prev, idx = c['start'], c['index']
    return cues


def webvtt(text):
    blocks = re.split(r'\n[ \t]*\n+', (text or '').replace('\r\n','\n').strip().lstrip('\ufeff'))
    require(blocks[0].startswith('WEBVTT'), 'invalid_timing')
    cues = []
    for block in blocks[1:]:
        if block.startswith(('NOTE ', 'NOTE\n','STYLE\n','REGION\n')):
            continue
        lines = block.splitlines()
        if lines and '-->' not in lines[0]:
            lines.pop(0)
        require(len(lines) > 1, 'invalid_timing')
        parts = lines.pop(0).split()
        require(len(parts) >= 3 and parts[1] == '-->', 'invalid_timing')
        raw = '\n'.join(lines)
        voice = re.fullmatch(r'<v\s+([^>]+)>(.*?)(?:</v>)?', raw, re.S)
        cues.append(dict(index=len(cues), start=stamp(parts[0]), end=stamp(parts[2]),
                         speaker=html.unescape(voice[1]) if voice else '',
                         text=html.unescape(voice[2] if voice else raw)))
    return valid_cues(cues)


def captions(cues, start, end, shift=0):
    blocks = []
    for c in valid_cues(cues):
        a, b = max(start, c['start']+shift), min(end, c['end']+shift)
        if b <= a:
            continue
        label = html.escape(c['speaker'] or '').replace('\n',' ').replace('\r',' ')
        text = html.escape(c['text']).replace('\r','').replace('\n\n','\n \n')
        if label:
            text = f'<v {label}>{text}</v>'
        blocks.append(f'{timecode(a-start)} --> {timecode(b-start)}\n{text}')
    require(blocks, 'missing_captions')
    return ('WEBVTT\n\n'+'\n\n'.join(blocks)+'\n').encode()


@dataclass(frozen=True)
class Part:
    offset: int
    duration: int
    media: tuple
    revision: str
    size: int = 0
    etag: str = ''


def span(cues, parts, selection):
    valid_cues(cues)
    require(isinstance(selection, dict), 'invalid_timing')
    first, last, shift, context = (selection.get(k,d) for k,d in
                                    [('first',None),('last',None),('shift',0),('context',30000)])
    require(all(type(i) is int for i in (first,last,shift,context)) and
            first <= last and 0 <= context <= 30000 and abs(shift)<=60000, 'invalid_timing')
    by_id = {c['index']:c for c in cues}
    require(first in by_id and last in by_id, 'invalid_cue')
    start, end = by_id[first]['start']+shift, by_id[last]['end']+shift
    require(0 < end-start <= 600000, 'invalid_timing')
    matches = [p for p in parts if p.offset < end and p.offset+p.duration > start]
    require(len(matches)==1, 'ambiguous_part')
    part = matches[0]
    require(part.offset <= start < end <= part.offset+part.duration, 'outside_part')
    left = max(start-context,part.offset)
    right = min(end+context,part.offset+part.duration)
    require(not any(p is not part and p.offset < right and p.offset+p.duration > left for p in parts),
            'ambiguous_part')
    return part, dict(first=first,last=last,shift=shift,context=context,start=left,end=right)
