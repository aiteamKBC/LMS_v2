"""Question-focused passage selection; never generates facts or source locators."""
import math
import re
from collections import Counter

from ..retrieval import STOP

QUESTION_WORDS = STOP | frozenset('according cite citation citations exact page pages material materials learning '
    'explain describe discuss identify outline give provide tell show detail details '
    'what which who when why how many much did do does was were be been being should could would '
    'their them they those these there it its from with by at on as into after before '
    'case study chapter book pdf reading says said stated state'.split())
METADATA = frozenset(('description', 'summary', 'learning_outcomes'))
ASSESSMENT_SECTION = re.compile(r'\b(?:knowledge[ -]check|choose (?:one|the) (?:best|correct) answer|'
    r'answer\s*key|model\s*answers?|marking\s*scheme|assessment\s*solutions?|'
    r'before reading the answers|original practice questions)\b', re.I)


def single_letter_identifiers(question):
    return set(re.findall(r'(?i:\b(?:letter|variable|symbol)\s+)["\u201c\u2018\']?([A-Za-z])\b',question))


def definition_patterns(question, postgres=False):
    start,end=(r'\m',r'\M') if postgres else (r'\b',r'\b')
    return [start+re.escape(word)+end+r'\s*(?:=|:|stands\s+for'+end+'|means'+end+'|denotes'+end+'|represents'+end+')'
        for word in sorted(single_letter_identifiers(question))]


def question_focus(question):
    """Remove citation boilerplate while retaining source/scenario constraints.

    A case name inside a PDF can differ from the activity title. Dropping its
    attribution would turn a specific case question into an unrelated generic
    search. Body-only SQL ranking and the metadata penalty handle title bias.
    """
    text = question.strip()
    text = re.sub(r'\b(?:cite|quote)\s+(?:the |an? |both |your )?(?:exact |relevant |supporting )?'
                  r'(?:pages?|sources?|materials?|evidence|references?)\b(?:\s+separately)?[.!]?\s*$','',text,flags=re.I)
    return text.strip() or question.strip()


def question_subject(question):
    """Score answer coverage independently of a repeated source name/header."""
    text = question_focus(question)
    attribution = re.match(r'^(?:according to|in|from)\b[^?\n]*?,\s*(?=(?:what|which|who|when|why|how)\b)',text,re.I)
    if attribution and re.search(r'\b(?:week|case|chapter|book|reading|lesson|document|material)\b',attribution[0],re.I):
        return text[attribution.end():], attribution[0]
    return text, ''


def stem(word):
    word = word.casefold()
    if len(word)>5 and word.endswith('ies'): return word[:-3]+'y'
    if len(word)>6 and word.endswith('ing'): return word[:-3]
    if len(word)>5 and word.endswith('ed'): return word[:-2]
    if len(word)>4 and word.endswith('s') and not word.endswith(('ss','is')): return word[:-1]
    return word


def content_terms(text):
    return set(content_tokens(text))


def content_tokens(text):
    return [stem(w) for w in re.findall(r'\w+', text.casefold()) if len(w)>1 and w not in QUESTION_WORDS]


def text_shingles(text):
    words = re.findall(r'\w+', text.casefold())
    return set(zip(*(words[offset:] for offset in range(5))))


def page_identity(row):
    # Different files may use the same physical page number. Never merge them.
    return (row.get('component_id'), row.get('canonical_key') or row.get('source_id'),
            row.get('locator_kind'),row.get('page_start'),row.get('page_end'),row.get('section_path'))


def select_passages(rows, question, limit=4):
    """Relevance first, then new question coverage and nonredundant evidence.

    A second useful page may outrank a weak hit from a new component. All text,
    page boundaries and IDs are returned unchanged from authorized candidates.
    """
    rows = [r for r in rows if not ASSESSMENT_SECTION.search(r['text'])]
    if not rows: return []
    query = content_terms(question_subject(question)[0])
    query_tokens = content_tokens(question_subject(question)[0])
    query_pairs = set(zip(query_tokens, query_tokens[1:]))
    bodies = [content_terms(r['text']) for r in rows]
    shingles = [text_shingles(r['text']) for r in rows]
    frequencies = Counter(w for body in bodies for w in body & query)
    weights = {w: 1+math.log((len(rows)+1)/(frequencies[w]+1)) for w in query}
    total = sum(weights.values()) or 1
    peak = max((float(r.get('rank') or 0) for r in rows),default=0) or 1
    scores = []
    definitions = definition_patterns(question)
    for i,(row,body) in enumerate(zip(rows,bodies)):
        coverage = sum(weights[w] for w in query & body)/total
        base = float(row.get('rank') or 0)/peak if 'rank' in row else 1/(1+i*.05)
        value = .60*base+.40*coverage
        # Preserve the relationship asked about, not just a bag of matching
        # nouns scattered through a long document. Only query-derived pairs
        # contribute; no answer vocabulary or curriculum-specific rules.
        tokens = content_tokens(row['text'])
        pairs = set(zip(tokens, tokens[1:]))
        value += .50*len(query_pairs & pairs)/max(1,len(query_pairs))
        if definitions:
            value += .35*sum(bool(re.search(pattern,row['text'],re.I)) for pattern in definitions)/len(definitions)
        if row.get('locator_kind')=='field' and row.get('section_path') in METADATA:
            value *= .45
        scores.append(value)
    chosen, used, covered, remaining = [], set(), set(), list(range(len(rows)))
    while remaining and len(chosen)<limit:
        def score(i):
            novelty = sum(weights[w] for w in (bodies[i]&query)-covered)/total
            overlap = max((len(bodies[i]&bodies[j])/max(1,len(bodies[i]|bodies[j])) for j in chosen),default=0)
            new_source = not any(rows[j].get('component_id')==rows[i].get('component_id') for j in chosen)
            return scores[i]+.20*novelty+.08*new_source-.25*overlap, -i
        winner=max(remaining,key=score); remaining.remove(winner)
        identity=page_identity(rows[winner])
        if identity in used: continue
        if any(rows[winner]['text'].strip()==rows[j]['text'].strip() for j in chosen): continue
        if any(shingles[winner] and len(shingles[winner]&shingles[j])/
                max(1,len(shingles[winner]|shingles[j])) > .85 for j in chosen): continue
        chosen.append(winner); used.add(identity); covered.update(bodies[winner]&query)
    return [rows[i] for i in chosen]


def evidence_gap(question, rows):
    """Conservative retrieval signal, not a claim that a factual answer exists."""
    if not rows: return 'no_passages'
    substantive=[r for r in rows if r.get('locator_kind')!='field' or r.get('section_path') not in METADATA]
    if not substantive: return 'metadata_only'
    definitions=definition_patterns(question)
    if definitions:
        if not all(any(re.search(pattern,r['text'],re.I) for r in substantive) for pattern in definitions):
            return 'identifier_definition_not_found'
        if content_terms(question_subject(question)[0]) <= {'letter','variable','symbol'}:
            return None
    query=content_terms(question_subject(question)[0])
    covered=set().union(*(content_terms(r['text']) for r in substantive))
    if query and len(query & covered)/len(query)<.55: return 'uncovered_question_terms'
    if re.search(r'\bhow (?:many|much)\b|\b(?:percentage|rate|number of)\b',question,re.I):
        if not any(re.search(r'\d|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|'
                            r'eleven|twelve|twenty|thirty|forty|fifty|hundred|thousand)\b',r['text'],re.I) for r in substantive):
            return 'quantity_not_found'
    return None


def refinement_query(question, rows):
    """Target an uncovered clause of the original question; invent no keywords."""
    focus,attribution=question_subject(question)
    covered=set().union(*(content_terms(r['text']) for r in rows)) if rows else set()
    clauses=[s.strip(' ?.\n') for s in re.split(r'[,;?]|\band\b',focus,flags=re.I) if len(content_terms(s))>=2]
    if clauses:
        clause=min(clauses,key=lambda s:len(content_terms(s)&covered)/len(content_terms(s)))
        if content_terms(clause)-covered: return attribution+clause
    return attribution+focus
