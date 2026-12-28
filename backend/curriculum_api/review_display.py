"""Public review labels for display and for newly frozen PDF definitions."""
import re


LABELS = {
    'mcm': 'Monthly Coaching Meeting',
    'pr': 'Progress Review',
    'progressreview': 'Progress Review',
    'prskillsradar': 'Progress Review + Skills Radar',
}


def public_review_label(classification):
    return LABELS.get(re.sub(r'[^a-z0-9]', '', str(classification or '').lower()))


def display_metadata(name, classification):
    label = public_review_label(classification)
    if not label:
        return {}
    topic = str(name or '').strip()
    simple = re.sub(r'[^a-z0-9]', '', topic.lower())
    simple = re.sub(r'\d+(?:new)?$', '', simple)
    generic = {'monthlycoachingmeeting', 'monthlycoaching', 'mcm', 'pr',
               'progressreview', 'progressreviewskillsradar', 'progressreviewskillzradar'}
    internal = re.search(r'^(?:phase\s+[a-z](?:[.\s]\d+)*(?:\s|$)|global\s+(?:mcm|pr)\b|(?:mcm|pr)\s+(?:custom\s+template|programme\s+override)\b|c\d+\s+test\b|review\s+test$)', topic, re.I)
    return {'displayName': label, 'displayTopic': topic if topic and simple not in generic and not internal else None}
