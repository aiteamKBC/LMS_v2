"""SQL text helpers: quoted identifiers and literals, and joined title or context values."""

from __future__ import annotations

from system_audit.timestamp_history.domain.source_catalogue import UNIT


def quote_ident(value):
    return '"' + str(value).replace('"', '""') + '"'


def _literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def _text(column):
    return f"coalesce(cast({quote_ident(column)} as text), '')" if column else "''"


def _joined(columns):
    present = [column for column in columns if column]
    if not present:
        return "''"
    return f' || {_literal(UNIT)} || '.join(_text(column) for column in present)
