"""Local retrieval over a single verified assignment's curriculum subgraph.

BM25, KSB concepts, authored graph paths and optional local neural similarity
are ranked separately.
No learner data, query vectors or cross-programme indices are persisted.
"""
from collections import Counter, defaultdict
from math import fsum, log, sqrt
import re


VERSION = 'mcm-hybrid-v2'
STOP = set("""the and for are from with have has your you this that these those
was were our into how will can could their they when what which who where why
its all not but also about any more than should would been had use using
learner learners coach learning assignment week module lesson programme""".split())


def terms(text):
    return Counter(t for t in re.findall(r'\b[^\W_]{2,}\b', text.casefold())
                   if t not in STOP and not t.isdecimal())


def chunks(text, limit=1200):
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            end = max(text.rfind(' ', start + limit // 2, end), 0) or end
        value = text[start:end].strip()
        if value:
            yield value
        start = end


def unit(vector):
    length = sqrt(fsum(value * value for value in vector.values()))
    return {k: value / length for k, value in vector.items()} if length else {}


def dot(a, b):
    if len(b) < len(a):
        a, b = b, a
    return fsum(value * b.get(k, 0) for k, value in a.items())


def idf(documents):
    frequency = Counter(term for doc in documents for term in doc)
    return {term: log((len(documents) + 1) / (n + .5)) for term, n in frequency.items()}


def bm25(query, documents):
    weights = idf(documents)
    average = sum(sum(d.values()) for d in documents) / len(documents) or 1
    scores = []
    for doc in documents:
        normaliser = 1.2 * (.25 + .75 * sum(doc.values()) / average)
        scores.append(fsum(weights[t] * (1 + log(query[t])) * n * 2.2 / (n + normaliser)
                           for t, n in doc.items() if t in query))
    return scores


def concept_scores(query, documents, concepts):
    """Project text to a sparse vector of TF-IDF similarities to KSBs."""
    weights = idf(concepts)

    def vector(doc):
        return unit({t: weights[t] * (1 + log(n)) for t, n in doc.items() if t in weights})

    basis = [vector(concept) for concept in concepts]

    def project(doc):
        v = vector(doc)
        return unit({i: s for i, concept in enumerate(basis) if (s := dot(v, concept))})

    focus = project(query)
    return [dot(focus, project(doc)) for doc in documents]


def rank(passages, materials, catalogue, transcript, *, semantic=None):
    """Fuse ranks, giving ties the same rank. Keep only explicit edges as provenance."""
    if not passages:
        return []
    concepts = {k['code'].strip().upper(): terms(k['description']) for k in catalogue}
    task_codes = {m['text'] for m in materials if m['kind'] == 'mappedKsb'} & concepts.keys()
    # Traverse assignment -> KSB <- component -> passage. An inferred topic
    # similarity can never create an authored skill link.
    by_code = defaultdict(set)
    for passage in passages:
        for code in passage['codes'] & concepts.keys():
            by_code[code].add(passage['component'])
    links = defaultdict(list)
    for code in sorted(task_codes):
        for component in by_code[code]:
            links[component].append(code)

    focus = [m['text'] for m in materials if m['kind'] in
             ('brief', 'instructions', 'learningOutcome', 'rubric', 'submission', 'submittedFile')]
    query = terms(' '.join(focus))
    speech = terms(transcript)
    # Speech can emphasise a topic in the submission, never introduce a
    # different topic or a learner from a neighbouring assignment.
    for term in query:
        if term in speech:
            query[term] += 1
    docs = [terms(p['text']) for p in passages]
    channels = {
        'lexical': bm25(query, docs),
        'concept': concept_scores(query, docs, list(concepts.values())),
        'graph': [len(links[p['component']]) for p in passages],
    }
    if semantic and query:
        # Never embed the transcript, model answer or unrelated lesson metadata.
        scores = semantic(focus, [p['text'] for p in passages])
        if scores is not None:
            channels['neural'] = scores
    fused = [0.] * len(passages)
    for scores in channels.values():
        positions = {value: i for i, value in enumerate(sorted(set(scores), reverse=True), 1)}
        for i, value in enumerate(scores):
            if value > 0:
                fused[i] += 1 / (60 + positions[value])

    selected, seen = [], set()
    for i in sorted(range(len(passages)), key=lambda i: -fused[i]):
        p = passages[i]
        key = p['text'].casefold()
        if key in seen:
            continue
        seen.add(key)
        selected.append(dict(kind=p['kind'], text=p['text'], source=p['source'],
                             via=[name for name, scores in channels.items() if scores[i] > 0],
                             sharedKsb=links[p['component']]))
        if len(selected) == 6:
            break
    return selected
