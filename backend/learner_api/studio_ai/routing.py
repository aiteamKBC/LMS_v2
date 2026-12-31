"""Bounded deterministic routing before model planning; no new data services."""
import json
from pathlib import Path
import re
from .context import authorize
from .navigation import destination
from .recommendations import is_learning
from .content_question import is_content_question

# One code-owned registry shared with the actual frontend, never request content.
REGISTRY = json.loads((Path(__file__).resolve().parents[3] /
    'frontend/src/features/studio/ai/platformCapabilities.json').read_text(encoding='utf-8'))
USAGE = re.compile(r'\b(how|where|access|open|use|find|play|start|navigate|help|what is|what are|can i|is|are|tell me|why|show|switch|change)\b', re.I)
CONTENT = re.compile(r'\b(explain|summari[sz]e|compare|transcript|(?:quiz|assessment|correct|model)\s+answers?|solutions?|write my|do my|submit for me)\b', re.I)
MAX_CONTENT_QUERY_CHARS = 3000  # Same bound as an accepted chat message.

def normalized(value):
    return re.sub(r'[^\w]+', ' ', value.casefold()).strip()

def platform_features(text):
    if is_content_question(text): return []
    intent = re.sub(r'\bexplain\s+how(?=\s+(?:to\b|(?:do|can|should) i\b))', 'how', text, flags=re.I)
    if re.search(r'\bwhat (?:is|are)\b.+\b(?:in|from|according to)\b|\bwhat (?:does|do)\b.+\b(?:say|mean|teach|cover)\b', text, re.I): return []
    if not USAGE.search(intent) or CONTENT.search(intent): return []
    query = ' ' + normalized(text) + ' '
    return [f for f in REGISTRY if any(' ' + alias + ' ' in query for alias in f['aliases'])][:3]

def add_action(tools, identifier, kind='activity'):
    action = destination(tools.context, kind, identifier)
    if action and action not in tools.actions and len(tools.actions) < 4: tools.actions.append(action)

def point_for(context, text):
    match = re.search(r'\b(?:learning\s+)?point\s+(\d+)\b', text, re.I)
    if not match: return None
    number = int(match[1])
    candidates = [p for p in context['learningPoints'] if p.get('number') == number
        or re.search(rf'\b(?:learning\s+)?point\s+0?{number}\b', p['title'], re.I)]
    return candidates[0] if len(candidates) == 1 else None


def educational_query(messages):
    """Recognize teaching questions without a separate model planning call."""
    text = messages[-1]['content'].strip() if messages else ''
    text = re.sub(r'^(?:can|could|would) you\s+(?:please\s+)?', '', text, flags=re.I)
    text = re.sub(r"^what['’]s\b", 'what is', text, flags=re.I)
    if len(text) > MAX_CONTENT_QUERY_CHARS or re.search(r'\b(compare|comparison|difference between|summari[sz]e|summary|transcripts?)\b', text, re.I):
        return None
    if is_content_question(text):
        return text
    if len(text) > 240:
        return None
    if re.search(r'^what (?:is|are) (?:my|the|this|current|selected) (?:week|module|activities|activity|progress|schedule)\b', text, re.I):
        return None
    if re.search(r'\b(example|simpler|simplify|explain that|explain it)\b', text, re.I):
        previous = next((m['content'] for m in reversed(messages[:-1]) if m['role'] == 'user'), '')
        topic = educational_query([{'role': 'user', 'content': previous}]) if previous else None
        if topic:
            return topic
    if (re.search(r'^(?:please\s+)?(?:what (?:is|are)\b|what does\b.+\b(?:mean|stand for|do)\b|define\b|meaning of\b|explain\b|tell me about\b|why\b|how (?:does|do|can|should)\b)', text, re.I)
            or re.search(r'^what\b.*\b(?:case|reading|chapter)\b.*\b(?:illustrate|teach|show)\b',text,re.I)
            or re.fullmatch(r'[A-Z]{2,8}\??', text)):
        return text
    return None

def teaching_query(messages):
    """Explicit content questions retain their full query before generation."""
    text=messages[-1]['content'].strip() if messages else ''
    if (not text or len(text)>MAX_CONTENT_QUERY_CHARS
            or (len(text)>240 and not is_content_question(text)) or platform_features(text)):
        return None
    if re.search(r'\b(example|simpler|simplify|explain that|explain it|how does that|why is that)\b',text,re.I):
        prior=next((i for i in range(len(messages)-2,-1,-1) if messages[i]['role']=='user'),None)
        if prior is not None:
            topic=teaching_query(messages[:prior+1])
            if topic:return topic
    return educational_query(messages) or (text if re.search(
        r'^(?:please\s+)?(?:compare|contrast|summari[sz]e|summary|what is the difference)\b',text,re.I) else None)


def prepare(tools, messages):
    """Return local final text, or seed verified evidence for one streamed answer."""
    authorize(tools.account, tools.kind, tools.pk)
    text = messages[-1]['content'] if messages else ''
    features = platform_features(text)
    if features:
        return '\n\n'.join(f"{f['title']}\n{f['purpose']}\nLocation: {f['location']}\n" +
            '\n'.join(f'{i+1}. {step}' for i, step in enumerate(f['steps'])) +
            f"\nAvailability: {f['availability']}\nThese are platform instructions; direct access must be verified in the current Studio screen."
            for f in features)
    context = tools.context
    rows = context['activities']
    point = point_for(context, text)
    # Exact assigned titles/IDs only. Ambiguous or semantic questions still use tools.
    if re.search(r'\b(open|find|where|show|navigate|access)\b', text, re.I) and not CONTENT.search(text) and not is_content_question(text):
        matches = [a for a in rows if a['available'] and (normalized(a['title']) and normalized(a['title']) in normalized(text)
            or re.search(r'\bid\s*[:=]?\s*' + re.escape(a['id']) + r'(?!\w)', text, re.I))]
        if len(matches) == 1:
            if not is_learning(matches[0]):
                add_action(tools, context['weekId'], 'week')
                return f"{matches[0]['title']} belongs to the week overview. Open the selected week to view it; it is not a Reading Room activity."
            add_action(tools, matches[0]['id'])
            return f"Use the button below to open {matches[0]['title']} in {context['weekTitle']}."
        if point and re.search(r'\b(open|find|where|show|navigate)\b', text, re.I):
            add_action(tools, point['id'], 'point')
            return f"Use the button below to open {point['title']} in {context['weekTitle']}."
    summary = bool(re.search(r'\b(summari[sz]e|summary)\b', text, re.I))
    transcript = bool(re.search(r'\btranscripts?\b', text, re.I))
    if context.get('_teachingOnly') and re.search(r'\b(?:learning\s+)?point\s+\d+\b', text, re.I) and not point:
        return 'That Learning Point is not uniquely verified in your selected week. Choose an assigned Point or name the exact resource.'
    if context.get('_teachingOnly'):
        query = teaching_query(messages)
        if query:
            tools.prepared_evidence = tools.execute('search_week_content', {
                'query': query, 'point_id': point['id'] if point else '',
                'component_id': '' if summary and re.search(r'\bweek\b',text,re.I) else context.get('activeActivityId') or ''})
            return None
    educational = educational_query(messages)
    if not (summary or transcript or educational): return None
    if re.search(r'\b(?:learning\s+)?point\s+\d+\b', text, re.I) and not point:
        return 'That Learning Point is not uniquely verified in your selected week. Choose an assigned Point or name the exact resource.'
    candidates = [a for a in rows if not point or a['id'] in point['componentIds']]
    component = context.get('activeActivityId') or ''
    if transcript:
        candidates = [a for a in candidates if a['type'] in ('audio', 'podcast', 'video') and not a['isQuiz']]
        exact = [a for a in candidates if normalized(a['title']) in normalized(text)]
        if exact: candidates = exact
        elif re.search(r'\baudiobook\b', text, re.I):
            candidates = [a for a in candidates if 'audiobook' in normalized(a['title'])]
        elif component: candidates = [a for a in candidates if a['id'] == component]
        if len(candidates) != 1:
            for a in candidates[:4]: add_action(tools, a['id'])
            return 'Choose the exact assigned recording before I check its transcript. I will not substitute a different recording.'
        component = candidates[0]['id']
    result = tools.execute('search_week_content', {'query': ('summary transcript' if transcript else educational or text[:240]),
        'point_id': point['id'] if point else '', 'component_id': component})
    tools.prepared_evidence = result
    # Even an empty/disabled result is useful: answer naturally in one request,
    # with an explicit server-owned status instead of an invented failed search.
    if educational and not (summary or transcript): return None
    sources = result.get('sources', [])
    if transcript:
        sources = [s for s in sources if s['reference'] == 'Transcript' and s['componentId'] == component]
        tools.prepared_evidence = {**result, 'sources': sources}
        if not sources:
            add_action(tools, component)
            recording = candidates[0]
            for reading in recording.get('readingComponentIds', []): add_action(tools, reading)
            if any('approval' in str(gap).lower() for gap in result.get('limitations', [])):
                return 'Transcript retrieval is currently disabled pending content-processing approval. This is not evidence that the transcript is missing. You can open the verified assigned resource below.'
            return f"I checked the authorized transcript retrieval for {recording['title']}. No verified transcript excerpt was returned. This does not establish that every linked document lacks a transcript. Use the assigned recording or its verified linked reading below when available."
        return None
    # Extractive summaries cannot introduce unsupported comparisons/definitions.
    # They intentionally sacrifice paraphrase breadth when the source is truncated.
    if not sources:
        return 'No verified educational excerpt was returned for this request. I cannot produce a source-supported summary. Choose an available assigned resource or check the content-grounding setting.'
    parts = ['Source-supported excerpts for this summary (limited to retrieved text):']
    for source in sources:
        excerpt = source['excerpt'][:600]
        if len(source['excerpt']) > 600: excerpt = excerpt.rsplit(' ', 1)[0]
        parts.append(f"[{source['id']}] {source['title']} — {source['reference']}\n“{excerpt}”")
    parts.append('These are exact excerpts, not a complete-document summary. No additional definition or comparison is inferred from omitted text.')
    return '\n\n'.join(parts)
