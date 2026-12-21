"""Who created a quiz, and one page of the quiz list with its counts.

Moved from quiz_api/views.py unchanged.
"""
from django.db import DatabaseError
from django.http import JsonResponse
from django.utils import timezone
from login.permissions import _forbidden, _unauthenticated, _unavailable
from login.sessions import authenticate_request, session_unreadable
from quiz_api.models import QuizPackage
from quiz_api.placement.application.assignment_counts import (
    _sync_quiz_assignment_count,
    _sync_quiz_assignment_counts,
)
from quiz_api.quiz_payloads import serialize_quiz as _serialize_quiz


def _quiz_creation_author(request):
    """Snapshot the authenticated creator; never accept a posted author name."""
    try:
        account = authenticate_request(request)
        if account is not None:
            if account.role not in {"admin", "staff"}:
                return None, _forbidden(["admin", "staff"])
            name = str(account.display_name or "").strip() or str(account.email or "").strip()
        else:
            if session_unreadable(request):
                return None, _unauthenticated(request)
            # The API gate also supports the existing Django-auth session.
            user = getattr(request, "user", None)
            if user is None or not user.is_authenticated:
                return None, _unauthenticated(request)
            name = user.get_full_name().strip() or user.get_username().strip()
    except DatabaseError:
        return None, _unavailable()
    if not name:
        return None, JsonResponse({"error": "Your account name is unavailable. Please contact an administrator.",
                                   "code": "quiz_author_unavailable"}, status=400)
    # Keep the existing author column and historical values unchanged.
    return name[:QuizPackage._meta.get_field("author").max_length], None


def _quiz_list_page(request, queryset, *, trash=False):
    """One page of the Quiz Workspace list, plus the header figures for every match.

    The unpaged list serialized all ~5,400 quizzes (6 MB) and resolved every
    one's assignment count to show ten. Here only the page's quizzes are counted
    and serialized; the header totals are one aggregate over the same filters.
    Callers that send no ``page`` keep the old response unchanged.
    """
    from django.db.models import Count, Q, Sum
    from django.db.models.functions import Coalesce
    from django.utils.dateparse import parse_datetime

    def bound(name):
        raw = (request.GET.get(name) or '').strip()
        if not raw:
            return None
        value = parse_datetime(raw)
        if value is None:
            raise ValueError(name)
        return value if timezone.is_aware(value) else timezone.make_aware(value)

    try:
        updated_from, updated_to = bound('from'), bound('to')
        page_size = max(1, min(100, int(request.GET.get('pageSize') or 10)))
        page = max(1, int(request.GET.get('page') or 1))
    except ValueError:
        return JsonResponse({'error': 'Invalid quiz list filter.'}, status=400)
    if updated_from is not None:
        queryset = queryset.filter(updated_at__gte=updated_from)
    if updated_to is not None:
        queryset = queryset.filter(updated_at__lte=updated_to)
    summary = queryset.aggregate(
        total=Count('id'),
        published=Count('id', filter=Q(status='published')),
        draft=Count('id', filter=Q(status='draft')),
        validationIssues=Count('id', filter=Q(schema_valid=False)),
        questions=Coalesce(Sum('questions'), 0),
    )
    total_pages = max(1, -(-summary['total'] // page_size))
    page = min(page, total_pages)
    start = (page - 1) * page_size
    rows = list(queryset.order_by('-updated_at', 'title', 'id')[start:start + page_size])
    rows = _sync_quiz_assignment_counts(rows, persist=False)
    if trash:
        rows = [_sync_quiz_assignment_count(quiz, persist=False) for quiz in rows]
    response = JsonResponse({
        'results': [_serialize_quiz(quiz) for quiz in rows],
        'summary': summary,
        'pagination': {'page': page, 'pageSize': page_size, 'total': summary['total'], 'totalPages': total_pages},
    })
    # Staff-only and changed by every quiz save, so never stored by a shared
    # cache and always revalidated: ConditionalGetMiddleware's ETag still
    # turns an unchanged page into a 304 without resending the body.
    response['Cache-Control'] = 'private, no-cache'
    return response
