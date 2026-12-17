"""Bounded request-local lexical retrieval with server-owned citations."""
import re
import time
from . import sources
from .navigation import destination

MAX_RESULTS = 4
MAX_EXCERPT = 1000
MAX_SOURCE_CHARS = 160000
STOP = frozenset('the a an and or to of in for is are this that my week please explain summarise summarize what does say about how where can i learn more topic selected same difference between define definition meaning mean means stand stands acronym term simple simply briefly me tell could would you'.split())


def terms(value):
    return {w for w in re.findall(r'\w+', value.casefold()) if len(w) > 1 and w not in STOP}


def query_matcher(query):
    """Bounded lexical initials matching, not an acronym dictionary or definition.

    Matches either direction using only the query and authorized candidate text.
    Matching initials rank a passage; they never assert an acronym's meaning.
    """
    query_terms = terms(query)
    raw_words = re.findall(r'[a-z]+', query.casefold())
    words = [w for w in raw_words if w not in STOP]
    abbreviations = {w.casefold() for w in re.findall(r'\b[A-Z]{2,8}\b', query)}
    if len(words) == 1 and 2 <= len(words[0]) <= 8:
        abbreviations.add(words[0])
    initials = set()
    for tokens in (raw_words, words):
        for length in range(2, 9):
            for start in range(max(0, len(tokens)-length+1)):
                phrase = tokens[start:start+length]
                if phrase[0] not in STOP and phrase[-1] not in STOP and sum(w not in STOP for w in phrase) >= 2:
                    initials.add(''.join(w[0] for w in phrase))

    def score(text):
        text_terms = terms(text)
        literal = len(query_terms & text_terms) * 2
        reverse = bool(initials & text_terms)
        expanded = False
        if abbreviations:
            # Sentence boundaries prevent accidental expansions across passages.
            for sentence in re.split(r'[.!?;\n]', text):
                raw = re.findall(r'[a-z]+', sentence.casefold())
                if any(''.join(w[0] for w in tokens[start:start+len(abbr)]) == abbr
                    for tokens in (raw, [w for w in raw if w not in STOP])
                    for abbr in abbreviations for start in range(max(0, len(tokens)-len(abbr)+1))):
                    expanded = True
                    break
        return literal + 3 * int(reverse or expanded)
    return score


class Retriever:
    def __init__(self, tools):
        self.tools, self.cache = tools, {}
        self.citations = {}
        self.calls = 0
        self.elapsed = 0

    def search(self, query, point_id='', component_id=''):
        from .context import authorize
        authorize(self.tools.account, self.tools.kind, self.tools.pk)
        self.calls += 1
        if self.calls > 2:
            return {'sources': [], 'retrieval': {'attempted': False, 'status': 'limited'}, 'limitations': ['retrieval_call_limit']}
        started = time.monotonic()
        try:
            return self._search(query, point_id, component_id, started)
        finally:
            self.elapsed += time.monotonic() - started

    def _search(self, query, point_id, component_id, started):
        context = self.tools.context
        points = context['learningPoints']
        point = next((p for p in points if p['id'] == point_id), None) if point_id else None
        if point_id and point is None:
            return {'sources': [], 'retrieval': {'attempted': False, 'status': 'invalid_scope'}, 'limitations': ['unassigned_point']}
        eligible = [a for a in context['activities'] if a['available'] and not a['isQuiz']
            and a['type'] in sources.SAFE_TYPES and not sources.protected(a['title'], a)
            and (not point or a['id'] in point['componentIds'])
            and (not component_id or a['id'] == component_id)]
        if component_id and not eligible:
            return {'sources': [], 'retrieval': {'attempted': False, 'status': 'invalid_scope'}, 'limitations': ['unassigned_or_protected_component']}
        query_terms = terms(query)
        relevance = query_matcher(query)
        overview = bool(point_id or component_id) and bool(re.search(r'\b(summari[sz]e|summary|overview)\b', query, re.I))
        eligible.sort(key=lambda a: -relevance(a['title'] + ' ' + str(a.get('sectionTitle') or '')))
        chosen = eligible[:24]
        rows = sources.read_rows(self.tools.account, self.tools.kind, self.tools.pk, context, [a['id'] for a in chosen]) if chosen else []
        by_id = {a['id']: a for a in chosen}
        candidates, gaps, consumed, files = [], [], 0, 0
        # Weekly text is the already-authorized canonical projection, not a fresh
        # global curriculum lookup. It is not part of the initial provider prompt.
        if not point_id and not component_id:
            for label, text in context.get('_weekContent', []):
                candidates.append((None, label, sources.plain(text)))
        for row in rows:
            if row['id'] not in by_id:
                continue
            if time.monotonic() - started > 4 or consumed >= MAX_SOURCE_CHARS:
                gaps.append('retrieval_budget'); break
            if row['id'] not in self.cache:
                has_file = any(sources.upload_path(sources.normalized_settings(row.get('settings')).get(k)) for k in sources.RESOURCE_KEYS)
                self.cache[row['id']] = sources.sections(row, allow_file=files < 3)
                files += int(has_file)
            sections, missing = self.cache[row['id']]
            gaps.extend(f"{row['id']}:{gap}" for gap in missing)
            for reference, text in sections:
                text = text[:max(0, MAX_SOURCE_CHARS - consumed)]
                consumed += len(text)
                candidates.append((row['id'], reference, text))
        if len(eligible) > 24:
            gaps.append('component_limit_refine_by_point')
        ranked = []
        for component, reference, text in candidates:
            activity = by_id.get(component)
            title = activity['title'] if activity else context['weekTitle']
            # Entire sections marked as solutions are excluded, never merely redacted.
            if re.search(r'\b(answer\s*key|model\s*answers?|assessment\s*solutions?|correct\s*answers?|marking\s*scheme)\b', text, re.I) or re.search(r'^\s*(solutions?|answers?)\s*:?\s*$', text, re.I | re.M):
                gaps.append('protected_section'); continue
            for start in range(0, len(text), 850):
                excerpt = text[start:start + MAX_EXCERPT].strip()
                score = relevance(excerpt + ' ' + title + ' ' + reference)
                if not excerpt or (query_terms and not score and not overview):
                    continue
                score += relevance(excerpt)
                ranked.append((score, component, title, reference, excerpt))
        ranked.sort(key=lambda item: -item[0])
        diverse, remainder, resources = [], [], set()
        for item in ranked:
            if item[1] in resources:
                remainder.append(item)
            else:
                diverse.append(item); resources.add(item[1])
        ranked = diverse + remainder
        result, seen = [], set()
        # Prefer source diversity before additional excerpts from the same section.
        for score, component, title, reference, excerpt in ranked:
            identity = (component, reference)
            if identity in seen:
                continue
            seen.add(identity)
            memberships = [p for p in points if component in p['componentIds']]
            point = memberships[0] if len(memberships) == 1 else None
            action = destination(context, 'activity', component) if component else destination(context, 'week', context['weekId'])
            if not action:
                continue
            source = dict(title=title, pointId=point['id'] if point else None,
                pointTitle=point['title'] if point else None, pointNumber=point.get('number') if point else None,
                reference=reference, moduleId=context['moduleId'], weekId=context['weekId'],
                physicalWeekId=context.get('_physicalWeekId'), componentId=component, action=action)
            existing = next((key for key, value in self.citations.items() if value == source), None)
            source_id = existing or f'S{len(self.citations) + 1}'
            self.citations[source_id] = source
            result.append(dict(id=source_id, **source, excerpt=excerpt))
            if len(result) >= MAX_RESULTS:
                break
        if not result:
            gaps.append('no_matching_authorized_text')
        return {'sources': result, 'retrieval': {'attempted': True,
                'status': 'partial' if any(gap != 'no_matching_authorized_text' for gap in gaps) else 'searched'}, 'limitations': sorted(set(gaps))[:30],
            'retrievalMs': round((time.monotonic() - started) * 1000, 2)}
