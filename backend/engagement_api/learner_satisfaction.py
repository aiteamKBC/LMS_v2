"""Private Communication Centre follow-up inbox. Never creates form responses or emails."""
import json

from django.db import models, transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods

from .feedback_scoring import answer_score, score_classification
from .models import Satisfaction
from .permissions import require_staff

PAGE_SIZE = 15
SCORES = {i: int(answer_score('rating', {'min': 1, 'max': 5}, i)) for i in range(1, 6)}
GROUPS = {
    name: [rating for rating, value in SCORES.items() if score_classification(value) == name]
    for name in ('negative', 'neutral', 'positive')
}
FOLLOW_UP = GROUPS['negative'] + GROUPS['neutral']


def _inbox(request):
    account = request.login_account
    if account.subject_type != 'staff' or not account.is_active:
        return Satisfaction.objects.none()
    return Satisfaction.objects.filter(assigned_login_id=account.pk)


def _row(item, *, full=False):
    percentage = SCORES[item.rating]
    row = {
        'id': item.pk, 'caseId': item.case_id, 'completedAt': item.completed_at,
        'viaCall': item.via_call, 'rating': item.rating, 'percentage': percentage,
        'classification': score_classification(percentage),
        'status': ('reviewed' if item.reviewed_at else 'open') if item.rating in FOLLOW_UP else 'none',
    }
    if full:
        row.update(answers=item.answers, reviewedAt=item.reviewed_at, version=item.version)
    return row


@never_cache
@require_GET
@require_staff
def collection(request):
    source = request.GET.get('source', 'all')
    band = request.GET.get('band', 'all')
    status = request.GET.get('status', 'all')
    page = request.GET.get('page', '1')
    if (source not in ('all', 'call', 'without') or band not in ('all', *GROUPS)
            or status not in ('all', 'open', 'reviewed') or not page.isascii()
            or not page.isdigit() or len(page) > 6 or int(page) < 1):
        return JsonResponse({'error': 'Invalid satisfaction filters.'}, status=400)
    items = _inbox(request)
    if source != 'all':
        items = items.filter(via_call=source == 'call')
    if band != 'all':
        items = items.filter(rating__in=GROUPS[band])
    if status != 'all':
        items = items.filter(rating__in=FOLLOW_UP, reviewed_at__isnull=status == 'open')
    counts = items.aggregate(
        total=models.Count('pk'),
        **{name: models.Count('pk', filter=models.Q(rating__in=values)) for name, values in GROUPS.items()},
        open=models.Count('pk', filter=models.Q(rating__in=FOLLOW_UP, reviewed_at__isnull=True)),
        importedAt=models.Max('imported_at'),
    )
    offset = (int(page) - 1) * PAGE_SIZE
    page_items = items.defer('answers', 'history').order_by('-completed_at', '-pk')[offset:offset + PAGE_SIZE]
    return JsonResponse({**counts, 'pageSize': PAGE_SIZE, 'items': [_row(item) for item in page_items]})


@never_cache
@require_http_methods(['GET', 'POST'])
@require_staff
@csrf_protect
@transaction.atomic
def detail(request, pk):
    items = _inbox(request)
    if request.method == 'POST':
        items = items.select_for_update()
    item = items.filter(pk=pk).first() if 0 < pk <= 2**53 - 1 else None
    if item is None:
        return JsonResponse({'error': 'Satisfaction record unavailable.'}, status=404)
    if request.method == 'POST':
        try:
            body = json.loads(request.body)
        except (ValueError, UnicodeError):
            body = None
        if (not isinstance(body, dict) or set(body) != {'status', 'version'}
                or body['status'] not in ('reviewed', 'open') or type(body['version']) is not int
                or item.rating not in FOLLOW_UP):
            return JsonResponse({'error': 'Invalid follow-up action.'}, status=400)
        if body['version'] != item.version:
            return JsonResponse({'error': 'This follow-up has changed. Refresh and try again.'}, status=409)
        if bool(item.reviewed_at) != (body['status'] == 'reviewed'):
            now = timezone.now()
            item.reviewed_at = now if body['status'] == 'reviewed' else None
            item.version += 1
            item.history.append({'by': request.login_account.pk, 'at': now.isoformat(), 'status': body['status']})
            item.save(update_fields=['reviewed_at', 'history', 'version'])
    return JsonResponse(_row(item, full=True))
