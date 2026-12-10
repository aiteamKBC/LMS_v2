"""Pure, answer-preserving Meeting Summary checks and additive repairs."""
from copy import deepcopy
from uuid import uuid4


SUMMARY_KEY = 'meeting_summary'
EDITABLE_STATUSES = frozenset({'not-scheduled', 'scheduled', 'in-progress'})


def walk_fields(definition, *, migrated=False):
    def visit(section, fields, depth=0):
        for field in fields or []:
            yield section, field, depth
            branches = (('ifTrue', 'ifTrue'), ('ifFalse', 'ifFalse')) if migrated else (
                ('yesFields', 'yes_fields'), ('noFields', 'no_fields'))
            for camel, snake in branches:
                yield from visit(section, field.get(camel, field.get(snake)), depth + 1)
    for section in definition.get('sections', []):
        yield from visit(section, section.get('fields'))


def summary_fields(definition, *, migrated=False):
    return [(section, field, depth) for section, field, depth in walk_fields(definition, migrated=migrated)
            if (field if migrated else field.get('configuration') or {}).get('semanticKey') == SUMMARY_KEY]


def require_summary(definition, *, migrated=False):
    matches = summary_fields(definition, migrated=migrated)
    if len(matches) != 1:
        raise ValueError('MCM and Progress Review templates need exactly one Meeting Summary question before activation.')
    section, field, depth = matches[0]
    kind = field.get('aptemType') if migrated else field.get('fieldType', field.get('field_type'))
    if kind not in ((1, 13) if migrated else ('text', 'text_multiline')) or depth or not section.get('enabled', True):
        raise ValueError('Meeting Summary must be a text question in an enabled section, outside conditional questions.')
    return field


def ensure_summary(definition, *, migrated=False):
    """Keep valid mappings; map one exact candidate or append an optional field.

    Never copy answers, guess at previous-session fields, or rename existing
    questions. Caller must exclude signed/frozen instances before persistence.
    """
    updated = deepcopy(definition)
    if summary_fields(updated, migrated=migrated):
        require_summary(updated, migrated=migrated)
        return updated, 'unchanged'
    normal = lambda text: ' '.join(str(text or '').casefold().split())
    candidates = []
    for section, field, depth in walk_fields(updated, migrated=migrated):
        kind = field.get('aptemType') if migrated else field.get('fieldType', field.get('field_type'))
        label = normal(field.get('title'))
        if (not depth and section.get('enabled', True)
                and kind in ((1, 13) if migrated else ('text', 'text_multiline'))
                and (label == 'meeting summary' or (label == 'summary' and normal(section.get('title')) == 'meeting summary'))):
            candidates.append(field)
    if len(candidates) > 1:
        raise ValueError('Several Meeting Summary questions exist; choose the intended field explicitly.')
    if candidates:
        field = candidates[0]
        if migrated:
            field['semanticKey'] = SUMMARY_KEY
        else:
            field['configuration'] = {**(field.get('configuration') or {}), 'semanticKey': SUMMARY_KEY}
        return updated, 'mapped-existing'
    sections = updated.setdefault('sections', [])
    if migrated:
        sections.append({'key': 'section-' + uuid4().hex, 'title': 'Meeting Summary',
                         'order': max((s.get('order', 0) for s in sections), default=-1) + 1,
                         'fields': [{'key': 'field-' + uuid4().hex, 'name': 'meeting_summary',
                                     'title': 'Meeting Summary', 'aptemType': 13, 'order': 0,
                                     'mandatory': False, 'semanticKey': SUMMARY_KEY}]})
    else:
        sections.append({'id': 'REVS-' + uuid4().hex.upper(), 'title': 'Meeting Summary',
                         'estimatedMinutes': 0, 'displayOrder': len(sections), 'enabled': True,
                         'fields': [{'id': 'REVF-' + uuid4().hex.upper(), 'title': 'Meeting Summary',
                                     'fieldType': 'text_multiline', 'displayOrder': 0, 'required': False,
                                     'configuration': {'semanticKey': SUMMARY_KEY}}]})
        if 'fieldCount' in updated:
            updated['fieldCount'] = sum(1 for _ in walk_fields(updated))
    return updated, 'added'


def inherit_summary(snapshot, template, *, status, signed=False, migrated=False):
    """Adopt just the summary mapping, using the master's stable field identity."""
    if status not in EDITABLE_STATUSES or signed:
        return deepcopy(snapshot), 'protected'
    if summary_fields(snapshot, migrated=migrated):
        require_summary(snapshot, migrated=migrated)
        return deepcopy(snapshot), 'unchanged'
    source = require_summary(template, migrated=migrated)
    source_section = summary_fields(template, migrated=migrated)[0][0]
    identity = 'key' if migrated else 'id'
    updated = deepcopy(snapshot)
    for section, field, depth in walk_fields(updated, migrated=migrated):
        if field.get(identity) == source[identity]:
            kind = field.get('aptemType') if migrated else field.get('fieldType')
            if kind not in ((1, 13) if migrated else ('text', 'text_multiline')) or depth or not section.get('enabled', True):
                raise ValueError('Existing summary field identity has incompatible metadata; review it before repair.')
            if migrated:
                field['semanticKey'] = SUMMARY_KEY
            else:
                field['configuration'] = {**(field.get('configuration') or {}), 'semanticKey': SUMMARY_KEY}
            return updated, 'mapped-existing'
    section = next((s for s in updated.setdefault('sections', []) if s.get(identity) == source_section[identity]), None)
    if section is not None:
        if not section.get('enabled', True):
            raise ValueError('The summary section is disabled in this snapshot; review it before repair.')
        section.setdefault('fields', []).append(deepcopy(source))
    else:
        section = deepcopy(source_section)
        section['fields'] = [deepcopy(source)]
        updated['sections'].append(section)
    if not migrated and 'fieldCount' in updated:
        updated['fieldCount'] = sum(1 for _ in walk_fields(updated))
    return updated, 'added'
