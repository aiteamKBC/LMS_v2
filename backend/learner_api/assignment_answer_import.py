"""Read a selected answer document without creating a stored evidence file.

Only the returned text is placed in the learner's editable answer. The normal
submission endpoint remains responsible for saving it and enforcing ownership,
submission locks and marking rules.
"""
from pathlib import Path

from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods

from login.permissions import learner_self_or_admin

from .assignment_answer_text import MAX_FILE_BYTES, AnswerTextError, extract_answer_text


@require_http_methods(['GET', 'POST'])
@learner_self_or_admin(kwarg='pk')
@csrf_protect
def import_assignment_answer(request, kind, pk):
    if kind not in {'commercial', 'apprenticeship'}:
        return JsonResponse({'error': 'Unknown learner kind.'}, status=400)
    if request.method == 'GET':
        response = JsonResponse({'csrfToken': get_token(request)})
    else:
        upload = request.FILES.get('file')
        if not upload or not upload.size:
            return JsonResponse({'error': 'Choose a PDF or Word answer file.'}, status=400)
        if upload.size > MAX_FILE_BYTES:
            return JsonResponse({'error': 'The answer file exceeds 50 MB.'}, status=413)
        if Path(upload.name).suffix.lower() not in {'.pdf', '.doc', '.docx'}:
            return JsonResponse({'error': 'Choose a PDF or Word answer file.'}, status=400)
        try:
            text = extract_answer_text(upload.read(MAX_FILE_BYTES + 1), upload.name)
        except AnswerTextError as exc:
            return JsonResponse({'error': str(exc)}, status=exc.status)
        response = JsonResponse({'answerText': text, 'filename': upload.name})
    response['Cache-Control'] = 'no-store'
    return response
