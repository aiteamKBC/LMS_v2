"""Read-only OTJ ledger over the normalized ``Last_audit`` mirror.

``audit_api.last_audit_ledger_views`` is the public facade for everything here.
It keeps four pinned helpers that the moved code imports, so it is loaded first:
whichever module of this package is imported, the facade finishes defining
those helpers before any layer module asks for them.
"""
import audit_api.last_audit_ledger_views  # noqa: F401 - load the facade (and its pinned helpers) first
