"""Keep curriculum.quiz_component_links in step with a component's ``linkedQuizId``.

The Module Builder, the MCP quiz tool and module duplication all state a
component's quiz in ``settings_json.linkedQuizId``. The relational table is the
authoritative Main Programme link, so every component write that carries that
key states the same fact here, in the caller's transaction:

* a numeric id links the component to exactly that quiz (any other row the
  component held is replaced), and never twice;
* an empty value is an explicit unlink and removes the component's rows;
* an absent key, or a value that is not a number, leaves the table alone.

Only rows of ``curriculum.components`` are touched. A Free Course component
shares the authoring entry point but lives in ``free_programme_components`` and
keeps its own placement table, so it never matches the join below. Unlinking
never touches the quiz, its attempts or its history.
"""
import json
import logging

from django.db import connection

logger = logging.getLogger(__name__)

UNLINK = None


def desired_links(payloads):
    """Return {component_id: quiz_id | UNLINK} for the payloads that state a link."""
    wanted = {}
    for payload in payloads or ():
        if not isinstance(payload, dict):
            continue
        component_id = str(payload.get('id') or '').strip()
        settings = payload.get('settings_json')
        if not component_id or settings is None:
            continue
        if isinstance(settings, (str, bytes)):
            try:
                settings = json.loads(settings or '{}')
            except (TypeError, ValueError):
                continue
        if not isinstance(settings, dict) or 'linkedQuizId' not in settings:
            continue
        reference = str(settings.get('linkedQuizId') if settings.get('linkedQuizId') is not None else '').strip()
        if not reference:
            wanted[component_id] = UNLINK
        elif reference.isdigit():
            wanted[component_id] = int(reference)
    return wanted


def sync_component_quiz_links(payloads):
    """Write the desired links; returns (linked, unlinked) row counts."""
    if connection.vendor != 'postgresql':
        return 0, 0
    wanted = desired_links(payloads)
    if not wanted:
        return 0, 0
    cleared = sorted(cid for cid, quiz in wanted.items() if quiz is UNLINK)
    linked = sorted((cid, quiz) for cid, quiz in wanted.items() if quiz is not UNLINK)
    removed = added = 0
    with connection.cursor() as cursor:
        if cleared:
            cursor.execute(
                'DELETE FROM curriculum.quiz_component_links l USING curriculum.components c '
                'WHERE c.id = l.component_id AND l.component_id = ANY(%s)',
                [cleared],
            )
            removed += cursor.rowcount
        if linked:
            component_ids = [cid for cid, _quiz in linked]
            quiz_ids = [quiz for _cid, quiz in linked]
            valid = (
                'SELECT w.component_id, w.quiz_id '
                'FROM unnest(%s::text[], %s::bigint[]) AS w(component_id, quiz_id) '
                'JOIN curriculum.components c ON c.id = w.component_id '
                'JOIN curriculum.quizzes q ON q.id = w.quiz_id'
            )
            # A component carries one quiz: drop its rows for any other quiz.
            cursor.execute(
                'DELETE FROM curriculum.quiz_component_links l USING (' + valid + ') v '
                'WHERE l.component_id = v.component_id AND l.quiz_id <> v.quiz_id',
                [component_ids, quiz_ids],
            )
            removed += cursor.rowcount
            cursor.execute(
                'INSERT INTO curriculum.quiz_component_links (quiz_id, component_id) '
                'SELECT v.quiz_id, v.component_id FROM (' + valid + ') v '
                'WHERE NOT EXISTS (SELECT 1 FROM curriculum.quiz_component_links x '
                'WHERE x.component_id = v.component_id AND x.quiz_id = v.quiz_id) '
                'ON CONFLICT DO NOTHING',
                [component_ids, quiz_ids],
            )
            added += cursor.rowcount
    if added or removed:
        logger.info('quiz_component_links synced: linked=%s unlinked=%s', added, removed)
    return added, removed
