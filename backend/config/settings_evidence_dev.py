"""Explicit Dev-only Evidence restoration configuration.

Select with DJANGO_SETTINGS_MODULE=config.settings_evidence_dev. The private
manifest stays outside Git. The reconciliation command additionally verifies
the actual database/branch before preview or writes; configuration is not
runtime database attestation.
"""
import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F401,F403
from audit_api.evidence_restoration import load_manifest


if os.environ.get('EVIDENCE_RESTORATION_ENVIRONMENT') != 'dev':
    raise ImproperlyConfigured('Evidence restoration settings require an explicit Dev environment.')

EVIDENCE_RESTORATION_MANIFEST = os.environ.get('EVIDENCE_RESTORATION_MANIFEST')
EVIDENCE_RESTORATION_SHA256 = os.environ.get('EVIDENCE_RESTORATION_SHA256')

if EVIDENCE_RESTORATION_SHA256 != '22bf4e8ff894c35494691faa14c2235428663c036db721dc6794f3939dfa6e0c':
    raise ImproperlyConfigured('Evidence restoration requires the reviewed manifest SHA256.')

_restoration_manifest = load_manifest(EVIDENCE_RESTORATION_MANIFEST, EVIDENCE_RESTORATION_SHA256)
if (_restoration_manifest['database'], _restoration_manifest['branch_id']) != (
        'neondb', 'br-raspy-sky-abvs8lq9'):
    raise ImproperlyConfigured('Evidence restoration manifest must target the approved Dev branch.')
if len(_restoration_manifest['records']) != 1433:
    raise ImproperlyConfigured('Evidence restoration manifest has an unexpected record count.')
del _restoration_manifest
