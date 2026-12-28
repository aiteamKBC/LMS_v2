"""Load the supplied, immutable PR/MCM rubric files without legacy label matching."""
from hashlib import sha256
import json
from pathlib import Path
import re

from .hub_assessment import InvalidAssessment, VERSIONS, validate_definition

ROOT = Path(__file__).with_name('criteria')


def evaluation_rules():
    raw = (ROOT / 'evaluation_rules.json').read_bytes()
    return json.loads(raw), sha256(raw).hexdigest()


def definition(kind):
    if kind not in VERSIONS:
        raise InvalidAssessment('Choose PR or MCM. Teaching uses its separate form.')
    raw = (ROOT / f'{kind}-criteria.md').read_bytes()
    text = raw.decode('utf-8-sig')
    version = re.search(r'^Version: `([^`]+)`\s*$', text, re.MULTILINE)
    headings = list(re.finditer(r'^### (\d+)\. (.+)\r?$', text, re.MULTILINE))
    if not version or not headings:
        raise InvalidAssessment('The approved criteria file is incomplete.')
    _, rules_version = evaluation_rules()
    extra = (ROOT / 'MCM-evidence-instructions.txt').read_text(encoding='utf-8-sig') if kind == 'MCM' else ''
    criteria = []
    for index, heading in enumerate(headings):
        if int(heading[1]) != index + 1:
            raise InvalidAssessment('Preserve the approved criterion order.')
        body = text[heading.end():headings[index + 1].start() if index + 1 < len(headings) else len(text)].strip()
        identity = re.match(r'ID: `([^`]+)`\s*', body)
        if not identity:
            raise InvalidAssessment('A supplied criterion has no stable ID.')
        content = body[identity.end():].strip()
        descriptor_matches = list(re.finditer(r'^\*\*(Gold|Green|Amber|Red):\*\* ', content, re.MULTILINE))
        descriptors = {}
        for descriptor_index, match in enumerate(descriptor_matches):
            end = descriptor_matches[descriptor_index + 1].start() if descriptor_index + 1 < len(descriptor_matches) else len(content)
            descriptors[match[1].lower()] = content[match.end():end].strip()
        guidance = content[:descriptor_matches[0].start()].strip() if descriptor_matches else content
        deterministic = 'duration' if identity[1] in ('pr.duration', 'mcm.duration') else 'timeframe' if identity[1] == 'pr.timeframe' else None
        criteria.append({'id': identity[1], 'label': heading[2].strip(), 'descriptors': descriptors,
                         'evidenceInstructions': guidance,
                         'scores': [1, 2, 3, 4, 5] if kind == 'PR' or deterministic == 'duration' else [1, 3, 5],
                         **({'deterministic': deterministic} if deterministic else {})})
    return validate_definition({
        'kind': kind, 'version': version[1], 'title': 'Progress Review Quality Assessment' if kind == 'PR' else 'Monthly Coaching Quality Assessment',
        'rulesVersion': rules_version, 'sourceHash': sha256(raw).hexdigest(), 'sourceText': text,
        'evidenceInstructions': text[:headings[0].start()].strip(),
        'additionalEvidenceInstructions': extra, 'criteria': criteria,
    })
