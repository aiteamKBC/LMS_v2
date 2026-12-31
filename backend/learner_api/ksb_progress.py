"""KSB progress derived from the assigned profile and completed plan units."""
from __future__ import annotations

from .ksb_codes import extract_ksb_codes, normalize_ksb_parent_code
from .training_plan_targets import achieved_component_identities, component_identity


def _text(value):
    return "" if value is None else str(value).strip()


def _code(value):
    return normalize_ksb_parent_code(value)


def _mapping_codes(component, required_ids):
    mappings = component.get('ksbMappings')
    if not isinstance(mappings, list):
        mappings = component.get('ksbs') if isinstance(component.get('ksbs'), list) else []
    result = set()
    for mapping in mappings:
        if not isinstance(mapping, dict):
            continue
        if mapping.get('is_excluded') or mapping.get('isExcluded'):
            continue
        if mapping.get('mapping_status', mapping.get('resolutionStatus', 'verified')) != 'verified':
            continue
        identity = mapping.get('standardKsbId', mapping.get('standard_ksb_id'))
        code = required_ids.get(str(identity))
        if code:
            result.add(code)
    return result


def _assigned_source(learner_profile):
    reference = _text(getattr(learner_profile, 'standard_ref', None))
    version = _text(getattr(learner_profile, 'standard_version', None))
    if not reference or not version:
        return '', None
    return f"standard:{reference.lower()}-v{version.replace('.', '-')}", None


# Importing django here keeps the pure calculation below usable in simple unit
# tests while still handling a missing reverse OneToOne relation in production.
from django.core.exceptions import ObjectDoesNotExist  # noqa: E402


def assigned_standard_title(source_id, profile_version=None):
    """Return only title metadata confirmed by the assigned source."""
    if source_id.lower().startswith('standard:'):
        from curriculum_api.reporting.infrastructure.source_catalogue_runtime import find_skills_england_standard

        standard = find_skills_england_standard(source_id.split(':', 1)[1])
        if standard:
            name = _text(standard.get('name'))
            version = _text(standard.get('version'))
            level = _text(standard.get('level'))
            heading = (
                name if 'apprenticeship standard' in name.casefold()
                else f'{name} Apprenticeship Standard' if name
                else 'Apprenticeship Standard'
            )
            parts = [heading]
            if version:
                parts.append(f'(v{version})')
            if level:
                parts.append(f'({level if level.casefold().startswith("level") else f"Level {level}"})')
            return ' '.join(parts)
    # A pinned custom profile version records its programme label. It is
    # confirmed assignment metadata, unlike guessing from arbitrary mappings.
    programme = _text(getattr(profile_version, 'programme', ''))
    return programme or 'Apprenticeship Standard progress'


def calculate_ksb_progress(learner_profile, detail, progress):
    """Required unique KSBs achieved through completed effective-plan units."""
    source_id, profile_version = _assigned_source(learner_profile)
    required_items = getattr(learner_profile, 'ksbs', None)
    required_codes = {
        _code(item.get('code') if isinstance(item, dict) else item)
        for item in (required_items if isinstance(required_items, list) else [])
        if _code(item.get('code') if isinstance(item, dict) else item)
    }
    required_ids = {str(item.get('standardKsbId', item.get('standard_ksb_id'))): _code(item.get('code'))
                    for item in (required_items or []) if isinstance(item, dict)
                    and item.get('standardKsbId', item.get('standard_ksb_id')) is not None}
    title = assigned_standard_title(source_id, profile_version)
    if not source_id or not required_codes:
        return {
            'available': False,
            'title': title,
            'reason': 'The learner has no authoritative assigned KSB profile.',
            'actualPercent': None,
            'expectedPercent': 100,
        }

    # Shared curriculum retains its authored version. Verify foreign IDs against
    # official rows, never against payload descriptions or matching codes alone.
    authored_ids = set()
    for component in detail.get('components') or []:
        if not isinstance(component, dict):
            continue
        for mapping in component.get('ksbMappings') or component.get('ksbs') or []:
            if not isinstance(mapping, dict):
                continue
            identity = mapping.get('standardKsbId', mapping.get('standard_ksb_id'))
            if (str(identity) not in required_ids and str(identity).isdigit()
                    and mapping.get('standardRef') == getattr(learner_profile, 'standard_ref', None)
                    and mapping.get('standardVersion')
                    and mapping['standardVersion'] != getattr(learner_profile, 'standard_version', None)):
                authored_ids.add(int(identity))
    if authored_ids:
        from django.db import connections
        from .ksb_definition_links import equivalent_definition_ids
        using = getattr(getattr(learner_profile, '_state', None), 'db', None) or 'enrolment'
        with connections[using].cursor() as cursor:
            pairs = equivalent_definition_ids(cursor, [int(i) for i in required_ids], authored_ids)
        for target, equivalents in pairs.items():
            for identity in equivalents:
                required_ids[str(identity)] = required_ids[str(target)]

    achieved_identities = achieved_component_identities(progress)
    completed_codes = set()
    for component in detail.get('components') or []:
        if not isinstance(component, dict):
            continue
        identity = component_identity(component)
        if identity and identity in achieved_identities:
            completed_codes.update(_mapping_codes(component, required_ids))
    achieved_required = completed_codes & required_codes
    actual, total = len(achieved_required), len(required_codes)
    percent = round(actual / total * 100, 2)
    variance = round(percent - 100, 2)
    return {
        'available': True,
        'title': title,
        'actual': actual,
        'expected': total,
        'planned': total,
        'actualPercent': percent,
        'expectedPercent': 100,
        'variancePercent': variance,
        'varianceDirection': 'above' if variance >= 0 else 'below',
        'achievedCodes': sorted(achieved_required),
        'requiredCodes': sorted(required_codes),
        'sourceId': source_id,
    }

