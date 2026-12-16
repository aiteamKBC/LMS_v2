"""Private reader state: bounded data only, never learning/completion evidence."""
import re

VERSION = re.compile(r'^[a-f0-9]{64}$')


def identity(component, version):
    if not isinstance(component, str) or not component.strip() or len(component) > 100:
        raise ValueError('Invalid reading component.')
    if not isinstance(version, str) or not VERSION.fullmatch(version):
        raise ValueError('Invalid source version.')
    return component, version


def validate(payload):
    if not isinstance(payload, dict) or set(payload) != {'expectedRevision', 'preferences', 'notes'}:
        raise ValueError('Send the complete reading workspace and its expected revision.')
    revision = payload['expectedRevision']
    if type(revision) is not int or revision < 0:
        raise ValueError('Invalid reading revision.')
    preferences = payload['preferences']
    if not isinstance(preferences, dict):
        raise ValueError('Invalid reading preferences.')
    enums = {'colourMode': ('paper', 'cream', 'monochrome', 'dark'), 'font': ('default', 'dyslexia', 'sans'),
             'highlightColour': ('yellow', 'green', 'pink'), 'textColour': ('ink', 'navy', 'teal')}
    numbers = {'fontSize': (12, 32), 'lineHeight': (1.3, 2.5), 'letterSpacing': (0, .15), 'speechRate': (.6, 1.4)}
    allowed = {*enums, *numbers, 'ruler', 'focusParagraph', 'voiceURI'}
    if set(preferences) - allowed:
        raise ValueError('Unknown reading preference.')
    for key, options in enums.items():
        if key in preferences and preferences[key] not in options:
            raise ValueError(f'Invalid {key}.')
    for key, (minimum, maximum) in numbers.items():
        if key in preferences and (type(preferences[key]) not in (int, float) or not minimum <= preferences[key] <= maximum):
            raise ValueError(f'Invalid {key}.')
    for key in ('ruler', 'focusParagraph'):
        if key in preferences and type(preferences[key]) is not bool:
            raise ValueError(f'Invalid {key}.')
    if 'voiceURI' in preferences and (not isinstance(preferences['voiceURI'], str) or len(preferences['voiceURI']) > 300):
        raise ValueError('Invalid voice.')
    notes = payload['notes']
    if not isinstance(notes, list) or len(notes) > 100:
        raise ValueError('Keep at most 100 notes per reading version.')
    seen = set()
    clean = []
    for note in notes:
        if not isinstance(note, dict) or set(note) - {'id', 'quote', 'note', 'colour', 'createdAt', 'updatedAt'}:
            raise ValueError('Invalid reading note.')
        for key, limit in (('id', 100), ('quote', 2000), ('note', 6000)):
            if not isinstance(note.get(key), str) or len(note[key]) > limit:
                raise ValueError(f'Invalid note {key}.')
        if not note['id'] or note['id'] in seen or not (note['quote'].strip() or note['note'].strip()):
            raise ValueError('Notes need unique identities and some text.')
        if note.get('colour') not in ('yellow', 'green', 'pink'):
            raise ValueError('Invalid note colour.')
        seen.add(note['id'])
        clean.append({key: note[key] for key in ('id', 'quote', 'note', 'colour')})
    return revision, dict(preferences), clean
