"""Revision capture: who wrote what, buffered per transaction and recorded on commit.

``curriculum_api.versioning`` is the public facade. Its wrappers are imported by
the modules here, and it imports these modules at its end, so it is imported
first, whichever module a caller names.
"""
import curriculum_api.versioning  # noqa: F401 - must be loaded before any module here
