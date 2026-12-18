"""Import an explicit, read-only projection from Communication Centre via stdin."""
import json
import sys
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from engagement_api.models import Satisfaction
from login.models import LoginAccount

TEXT = {'note', 'problem', 'agreed_action', 'coach', 'tutor', 'curriculum'}
RATINGS = {'coach_rating', 'tutor_rating', 'curriculum_rating'}
FIELDS = {'event_id', 'case_id', 'completed_at', 'via_call', 'rating', 'answers'}


def _valid_id(value):
    return type(value) is int and 0 < value <= 2**53 - 1


def _rating(value):
    return type(value) is int and 1 <= value <= 5


def _validate(row):
    if (not isinstance(row, dict) or set(row) != FIELDS or not _valid_id(row['event_id'])
            or not _valid_id(row['case_id']) or type(row['via_call']) is not bool
            or not _rating(row['rating']) or not isinstance(row['completed_at'], str)):
        raise CommandError('Invalid source record.')
    try:
        completed = datetime.fromisoformat(row['completed_at'].replace('Z', '+00:00'))
    except ValueError:
        raise CommandError('Invalid completion date.') from None
    answers = row['answers']
    if (timezone.is_naive(completed) or completed > timezone.now()
            or not isinstance(answers, dict) or set(answers) - TEXT - RATINGS
            or not all(isinstance(answers[k], str) and len(answers[k]) <= 4000
                       and '\x00' not in answers[k] for k in TEXT & answers.keys())
            or not all(_rating(answers[k]) for k in RATINGS & answers.keys())):
        raise CommandError('Invalid completion date or answer.')
    return {**row, 'completed_at': completed}


@transaction.atomic
def import_rows(rows, owner, expected):
    if not isinstance(rows, list) or not (0 < len(rows) == expected <= 10000) or not _valid_id(owner):
        raise CommandError('Check the source count and assigned account.')
    validated = [_validate(row) for row in rows]
    ids = {row['event_id'] for row in validated}
    if len(ids) != expected:
        raise CommandError('Duplicate source event.')
    if not LoginAccount.objects.filter(
            pk=owner, subject_type='staff', role__in=['staff', 'admin'], is_active=True).exists():
        raise CommandError('An active staff account is required.')
    existing = Satisfaction.objects.select_for_update().in_bulk(ids)
    pending = []
    for row in validated:
        current = existing.get(row['event_id'])
        if current is None:
            pending.append(Satisfaction(assigned_login_id=owner, **row))
        elif current.assigned_login_id != owner or any(getattr(current, k) != v for k, v in row.items()):
            raise CommandError('Source or owner changed. Review before importing.')
    Satisfaction.objects.bulk_create(pending, batch_size=250)
    return len(pending)


class Command(BaseCommand):
    help = 'Import completed learner satisfaction events from JSON on standard input.'

    def add_arguments(self, parser):
        parser.add_argument('--assigned-login-id', type=int, required=True)
        parser.add_argument('--expected-count', type=int, required=True)

    def handle(self, *args, **options):
        try:
            rows = json.load(sys.stdin)
        except ValueError:
            raise CommandError('Expected JSON on standard input.') from None
        count = import_rows(rows, options['assigned_login_id'], options['expected_count'])
        self.stdout.write(f'Imported {count}. Unchanged {len(rows) - count}.')
