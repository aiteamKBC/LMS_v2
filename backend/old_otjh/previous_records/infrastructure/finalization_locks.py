"""Finalization scope locks taken inside the caller's transaction."""
from django.db import connections
from old_otjh.previous_records.domain.record_tables import DB
from old_otjh.previous_records.infrastructure.query_transport import _query_alias


def lock_finalization_scopes(learner, months):
    from learner_api.canonical_learning import profile_by_aptem
    from learner_api.finalization_locks import lock_scopes
    connection = connections[_query_alias.get() or DB]
    if not connection.in_atomic_block:
        raise RuntimeError('Finalization requires the caller transaction.')
    with connection.cursor() as cursor:
        if learner.get('aptem_id') is not None:
            owner = profile_by_aptem(learner['aptem_id'], cursor=cursor)
        else:
            from learner_api.canonical_learning import require_profile
            owner = require_profile(learner['id'])
        lock_scopes(cursor, [(owner['id'], month) for month in months])
        cursor.execute('SELECT aptem_id,enrolment_id FROM "Learner".learners WHERE id=%s FOR SHARE', [owner['id']])
        fresh = cursor.fetchone()
        if not fresh or fresh != (owner.get('aptem_id'), owner.get('enrolment_id')):
            raise RuntimeError('Learner ownership changed; retry the entire transaction.')
    return owner
