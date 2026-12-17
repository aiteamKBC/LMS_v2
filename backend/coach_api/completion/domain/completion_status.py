"""Stable unavailable projection while Completion persistence is retired."""


def completion_summary(record):
    del record
    return {'state':'unavailable','source':'aptem','available':False,
            'reason':'completion_persistence_unavailable'}
