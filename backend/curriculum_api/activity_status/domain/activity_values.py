"""Pure values behind a learner activity's displayed status: the stable JSON encoding
and digest of saved rows, and the curriculum component reference of a row.
"""
import hashlib
import json

from django.core.serializers.json import DjangoJSONEncoder


def encode(value):
    return json.dumps(value, cls=DjangoJSONEncoder, sort_keys=True, separators=(',', ':'))


def digest(rows):
    return hashlib.sha256(encode(rows).encode()).hexdigest()


def component_reference(row):
    # The curriculum FK first; the text columns only where it was never set.
    return (str(row.get('curriculum_component_fk') or '').strip()
            or str(row.get('curriculum_component_ref') or '').strip()
            or str(row.get('component_ref') or '').strip())
