"""Compatibility alias: moved to curriculum_api.catalogue.api.module_live (2026-12-09).

The old name is the same module object, so patches on either name reach both.
Kept for the frozen sources in catalogue/tests/fixtures/legacy_snapshots, which
import this name at call time. Remove once nothing imports curriculum_api.module_live."""
import importlib
import sys

sys.modules[__name__] = importlib.import_module('curriculum_api.catalogue.api.module_live')
