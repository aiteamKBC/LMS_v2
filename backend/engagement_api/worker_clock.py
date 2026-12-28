"""One short claim per due page. Provider I/O never holds the clock row lock."""
from dataclasses import dataclass
import json
from uuid import uuid4

from django.db import connection


@dataclass(frozen=True)
class Page:
    name: str
    token: object
    generation: int
    checkpoint: dict

    def finish(self, seconds, **checkpoint):
        with connection.cursor() as cursor:
            cursor.execute("""UPDATE "Feedback".worker_clock SET lease=NULL,lease_until=NULL,
                due_at=CASE WHEN generation<>%s THEN now() ELSE now()+%s*interval '1 second' END,
                checkpoint=%s::jsonb WHERE name=%s AND lease=%s""",
                [self.generation, seconds, json.dumps(checkpoint), self.name, self.token])
            return cursor.rowcount == 1


def claim(name):
    token = uuid4()
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Feedback".worker_clock SET lease=%s,lease_until=now()+interval '10 minutes'
            WHERE name=%s AND due_at<=now() AND (lease_until IS NULL OR lease_until<=now())
            RETURNING generation,checkpoint::text""", [token, name])
        row = cursor.fetchone()
    return Page(name, token, row[0], json.loads(row[1])) if row else None


def expedite(name):
    with connection.cursor() as cursor:
        cursor.execute("""UPDATE "Feedback".worker_clock SET due_at=now(),generation=generation+1
            WHERE name=%s AND (due_at>now() OR lease IS NOT NULL)""", [name])


def pending(*names):
    """Read eligibility and nearest wake together. Claims still arbitrate concurrent work."""
    with connection.cursor() as cursor:
        cursor.execute("""SELECT name, ceil(extract(epoch FROM greatest(due_at,lease_until)-now()))
            FROM "Feedback".worker_clock WHERE name=ANY(%s)""", [list(names)])
        rows = dict(cursor.fetchall())
    if set(rows) != set(names):
        raise RuntimeError('Missing worker clock')
    return {name for name, seconds in rows.items() if seconds <= 0}, max(2, int(min(rows.values())))


def delay(*names):
    with connection.cursor() as cursor:
        cursor.execute("""SELECT ceil(extract(epoch FROM min(greatest(due_at,lease_until))-now()))
            FROM "Feedback".worker_clock WHERE name=ANY(%s)""", [list(names)])
        seconds = cursor.fetchone()[0]
        if seconds is None:
            raise RuntimeError('Missing worker clock')
    return max(2, int(seconds))
