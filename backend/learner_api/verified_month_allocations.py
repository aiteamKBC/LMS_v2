"""Apply an explicitly installed, identity-bound historical allocation policy.

The optional private policy is deployed only to the verified Dev checkout.
It changes a read projection, never the saved evidence or accepted duration.
An absent policy preserves existing behavior; malformed policies fail visibly.
"""
from datetime import datetime, timezone
from decimal import Decimal
from functools import lru_cache
import hashlib
import json
from pathlib import Path

MANIFEST_SHA256 = '46e7366a436056d17ea168085d4b4e021a740c12ce526a180c68fe54c4a4e915'
DEV_ENDPOINT = 'ep-odd-grass-ab4t9q2o'
POLICY_PATH = Path(__file__).resolve().parents[1] / '.runtime' / 'verified-month-allocations.json'
ADDITIONAL_POLICY_PATH = POLICY_PATH.with_name('verified-month-allocations-extra-20270102.json')
ADDITIONAL_POLICY_SHA256 = '416f3611895d68766ea3fb0aa4b14f885026d95e9775d21529c9f15a37011d18'
FIELDS = ('id', 'learner_id', 'kind', 'source_system', 'source_activity_id',
          'source_attempt_key', 'canonical_activity_key', 'actual_seconds',
          'reporting_month', 'submitted_at', 'declared_completed_at')
LINEAGE_FIELDS = ('source_activity_id', 'source_attempt_key', 'canonical_activity_key')


def identity_digest(entry, *, compact=False):
    values = {}
    for key in FIELDS:
        if compact and key in LINEAGE_FIELDS:
            continue
        value = entry.get(key)
        if value is not None:
            if key in ('submitted_at', 'declared_completed_at'):
                if isinstance(value, str):
                    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if value.tzinfo is None:
                    raise ValueError('Historical allocation requires timezone-aware evidence')
                value = value.astimezone(timezone.utc).isoformat()
            elif key == 'actual_seconds':
                value = str(Decimal(str(value)).normalize())
            else:
                value = str(value)
        values[key] = value
    return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()


def _additional_policy():
    """Optional, byte-bound, single-record Dev repair; never replace the original manifest."""
    if not ADDITIONAL_POLICY_PATH.exists():
        return {}
    raw = ADDITIONAL_POLICY_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ADDITIONAL_POLICY_SHA256:
        raise ValueError('Invalid additional verified monthly allocation receipt')
    policy = json.loads(raw)
    fingerprints = policy.get('entry_sha256', [])
    projections = policy.get('compact_entry_sha256', {})
    if (policy.get('format') != 1 or policy.get('dev_endpoint') != DEV_ENDPOINT
            or policy.get('seconds') != 5400
            or not isinstance(projections, dict) or len(projections) != 1
            or not isinstance(fingerprints, list) or len(fingerprints) != 1
            or set(projections.values()) != set(fingerprints)
            or any(not isinstance(item, str) or len(item) != 64
                   or any(char not in '0123456789abcdef' for char in item)
                   for item in [*fingerprints, *projections])):
        raise ValueError('Invalid additional verified monthly allocation receipt')
    return projections


@lru_cache(maxsize=1)
def installed_policy():
    if not POLICY_PATH.exists():
        if ADDITIONAL_POLICY_PATH.exists():
            raise ValueError('Original verified monthly allocation policy is required')
        return {}
    policy = json.loads(POLICY_PATH.read_text(encoding='utf-8'))
    fingerprints = policy.get('entry_sha256', [])
    projections = policy.get('compact_entry_sha256', {})
    if (policy.get('manifest_sha256') != MANIFEST_SHA256
            or policy.get('dev_endpoint') != DEV_ENDPOINT
            or policy.get('seconds') != 363600
            or len(fingerprints) != 12 or len(set(fingerprints)) != 12
            or not isinstance(projections, dict) or len(projections) != 12
            or set(projections.values()) != set(fingerprints)
            or any(not isinstance(item, str) or len(item) != 64
                   or any(char not in '0123456789abcdef' for char in item)
                   for item in [*fingerprints, *projections])):
        raise ValueError('Invalid verified monthly allocation policy')
    additional = _additional_policy()
    if (set(projections) & set(additional)
            or set(projections.values()) & set(additional.values())):
        raise ValueError('Verified monthly allocation receipt overlaps the original manifest')
    return {**projections, **additional}


def preserves_stored_month(entry):
    if (entry.get('kind') != 'extra_activity'
            or entry.get('source_system') != 'extra_activities'
            or entry.get('accepted') is not True or entry.get('deleted_at') is not None
            or entry.get('reporting_month') != '2026-10'):
        return False
    policy = installed_policy()
    if not policy:
        return False
    # A copied policy cannot activate on another application database target.
    from django.conf import settings
    hosts = [settings.DATABASES.get(alias, {}).get('HOST', '') for alias in ('default', 'enrolment')]
    allowed = {DEV_ENDPOINT + suffix + '.eu-west-2.aws.neon.tech' for suffix in ('', '-pooler')}
    if not all(host in allowed for host in hosts):
        return False
    expected = policy.get(identity_digest(entry, compact=True))
    if expected is None:
        return False
    present = [key in entry for key in LINEAGE_FIELDS]
    # Existing compact application readers retain the canonical row identity,
    # owner, saved instants and duration, but omit all three lineage columns.
    # Full rows must additionally match their complete retained lineage proof.
    if any(present):
        return all(present) and identity_digest(entry) == expected
    return True
