"""Pure comparison of SELECT-only catalog evidence; no connection or writes."""
import hashlib
import json


KEYS = {
    'columns': ('schema', 'table', 'column'),
    'functions': ('nspname', 'proname', 'args'),
    'triggers': ('nspname', 'relname', 'tgname'),
    'indexes': ('nspname', 'relname', 'indexname'),
    'constraints': ('relname', 'conname'),
}


def fingerprint(value):
    # Do not normalize SQL string literals: a literal change is significant.
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def compare(expected, actual):
    """Return differences without printing SQL, connection details or row data."""
    differences = []
    for group, fields in KEYS.items():
        def index(rows):
            result = {}
            for row in rows:
                key = tuple(row[field] for field in fields)
                if key in result:
                    raise ValueError('Duplicate catalog key: ' + repr(key))
                result[key] = row
            return result
        before, after = index(expected[group]), index(actual[group])
        for key in sorted(before.keys() | after.keys()):
            if key not in after:
                differences.append((group, key, 'missing'))
            elif key not in before:
                differences.append((group, key, 'unexpected'))
            elif fingerprint(before[key]) != fingerprint(after[key]):
                differences.append((group, key, 'definition_changed'))
    return differences


def assert_verified(expected, actual, *, branch_id):
    if branch_id != expected['branch'] or actual.get('branch') != branch_id:
        raise ValueError('Catalog evidence belongs to a different branch')
    differences = compare(expected, actual)
    if differences:
        raise ValueError('Canonical schema mismatch: ' + repr(differences))

