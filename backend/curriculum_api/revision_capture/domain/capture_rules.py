"""Merge window, snapshot slimming, source labels, actor kinds and context fields of a revision; no I/O.

Moved from curriculum_api/versioning.py unchanged.
"""
from datetime import timedelta


#: One person's saves to one record inside this window are one line.
MERGE_WINDOW = timedelta(minutes=10)
MERGEABLE_ACTIONS = frozenset({'updated'})
#: What an older revision keeps once a newer one exists: where it sat, so the
#: trail can still scope and label it. Created, recorded and deleted revisions
#: keep their whole copy (the trail shows it), and so does any revision a named
#: version points at, because comparing and restoring versions reads it. A
#: recorded revision is the only account of what a pre-history record held when
#: history first saw it; slimming it would leave the record with no origin at all.
SLIM_SNAPSHOT_KEYS = ('_context', 'programme_id', 'cohort_id', 'group_id', 'module_catalogue_id', 'week_id')
FULL_SNAPSHOT_ACTIONS = ('created', 'recorded', 'deleted')
# Every source label the system may record. Stable machine-readable
# identifiers, never UI text -- the reader turns them into words.
SOURCES = {
    'manual',        # a person pressed Save
    'auto-save',     # the builder saved on its own behalf; still the person's edit
    'module-builder',
    'tree-save',     # the programme tree writes a whole branch at once
    'import',        # a file or an external catalogue brought this in
    'upload',        # a file was attached to a component
    'duplicate',
    'wizard',
    'recalculation',  # the system worked this out from something else that moved
    'scheduled-job',
    'system',
    'api',
}
# What a browser is allowed to claim about its own save. A narrower set than
# SOURCES on purpose: `recalculation` and `scheduled-job` are assertions only the
# backend can honestly make, so a client naming one is ignored rather than
# believed. Anything unrecognised is dropped, so this column cannot become free
# text from the browser.
ALLOWED_SOURCES = {'auto-save', 'manual', 'module-builder', 'import', 'duplicate', 'wizard'}
# Actor kinds.
#
# `user` is a person who was signed in. `system` is the LMS acting on its own
# account -- a recalculation, a repair, a cascade -- and is never a claim about
# intent, only the honest reading of a write no person directly made. `job` is a
# scheduled or management-command run; `integration` is an external system
# (Microsoft Graph) writing back through us.
ACTOR_USER = 'user'
ACTOR_SYSTEM = 'system'
ACTOR_INTEGRATION = 'integration'
ACTOR_JOB = 'job'
ACTOR_TYPES = {ACTOR_USER, ACTOR_SYSTEM, ACTOR_INTEGRATION, ACTOR_JOB}
# The name a non-person actor is shown under. It has no email, because inventing
# one would put a real mailbox against a change nobody made.
SYSTEM_ACTOR_NAME = 'System'
NO_ACTOR = {'email': '', 'name': ''}
# The context is one dictionary on the thread, not a parameter threaded through
# every write helper. Nothing below it needs to know it exists: `record_rows`
# reads it once, at buffer time.
CONTEXT_FIELDS = ('actor_type', 'source', 'action', 'reason')
