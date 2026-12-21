"""Quiz list, create, detail and preview endpoints.

Moved from quiz_api/views.py unchanged; views re-exports every name, so urls and
patches on quiz_api.views keep working.
"""
import json
import logging
from pathlib import Path

from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from quiz_api import question_editor as quiz_editor
from quiz_api.answer_keys import quiz_publication_error
from quiz_api.authoring.domain.list_fields import (
    QUIZ_PICKER_FIELDS,
    _default_question_type_from_questions,
)
from quiz_api.authoring.domain.quiz_values import (
    ASSESSMENT_TYPES,
    _clean_assessment_type,
    _clean_quiz_status,
)
from quiz_api.authoring.infrastructure.quiz_listing import _quiz_creation_author, _quiz_list_page
from quiz_api.history import is_question_reference_violation, referenced_question_ids
from quiz_api.intake import intake_error
from quiz_api.models import QuizPackage, QuizQuestion
from quiz_api.placement.application.assignment_counts import (
    _sync_quiz_assignment_count,
    _sync_quiz_assignment_counts,
)
from quiz_api.placement.domain.placement_values import _build_week_id
from quiz_api.placement.infrastructure.programmes import _match_programme_catalogue_id
from quiz_api.policy import quiz_settings
from quiz_api.question_editor import question_key_payload as _question_key_payload
from quiz_api.question_editor import require_quizzes_table as _ensure_quiz_assessment_type_column
from quiz_api.question_import.domain.question_parsing import _package_type_from_extension
from quiz_api.question_import.infrastructure.package_files import (
    _extract_questions_from_upload,
    _validate_scorm,
    _validate_xml,
)
from quiz_api.question_import.infrastructure.question_store import (
    _save_questions,
    _store_question_images,
)
from quiz_api.question_types import normalise_question_type as _normalise_question_type
from quiz_api.quiz_payloads import serialize_quiz as _serialize_quiz

logger = logging.getLogger('quiz_api.views')


@csrf_exempt
@require_http_methods(["GET", "POST"])
def quizzes(request):
    if request.method == "POST":
        author, refusal = _quiz_creation_author(request)
        if refusal is not None:
            return refusal
    _ensure_quiz_assessment_type_column()
    if request.method == "GET":
        query = request.GET.get("search", "").strip()
        status = request.GET.get("status", "all")
        assessment_type = request.GET.get("assessmentType", "").strip().lower()
        queryset = QuizPackage.objects.all()
        if assessment_type in ASSESSMENT_TYPES:
            queryset = queryset.filter(assessment_type=assessment_type)
        else:
            queryset = queryset.exclude(assessment_type="checkpoint")
        if status == "all":
            queryset = queryset.exclude(status="trash")
        else:
            if status == "pending":
                queryset = queryset.filter(status__in=["pending", "validating"])
            else:
                queryset = queryset.filter(status=status)
        if query:
            queryset = queryset.filter(title__icontains=query)
        if request.GET.get('view') == 'picker':
            queryset = queryset.filter(free_course_week_id__isnull=True)
            # The authoring picker only links a quiz and displays its summary.
            # It does not use assignment counts, uploaded content or settings;
            # computing those here reads every linked curriculum component.
            return JsonResponse({'results': [
                {name: row[column] for name, column in QUIZ_PICKER_FIELDS.items()}
                for row in queryset.values(*QUIZ_PICKER_FIELDS.values())
            ]})
        if 'page' in request.GET:
            return _quiz_list_page(request, queryset, trash=status == "trash")
        quizzes_to_serialize = _sync_quiz_assignment_counts(queryset, persist=False)
        if status == "trash":
            quizzes_to_serialize = [_sync_quiz_assignment_count(quiz, persist=False) for quiz in quizzes_to_serialize]
        return JsonResponse({"results": [_serialize_quiz(quiz) for quiz in quizzes_to_serialize]})

    uploaded_file = request.FILES.get("file")
    if uploaded_file:
        extension = Path(uploaded_file.name).suffix.lower()
        package_type = _package_type_from_extension(extension)
        if package_type == "file":
            return JsonResponse({"error": "Unsupported quiz file type. Upload XML, SCORM ZIP, XLSX, XLSM or CSV."}, status=400)
        if package_type == "xml":
            valid, message, question_count, detected_title, parsed_questions, file_metadata = _validate_xml(uploaded_file)
        elif package_type == "scorm":
            valid, message, question_count, detected_title, parsed_questions, file_metadata = _validate_scorm(uploaded_file)
        else:
            valid, message, question_count, detected_title, parsed_questions, file_metadata = _extract_questions_from_upload(uploaded_file, package_type)

        title = request.POST.get("title") or detected_title or Path(uploaded_file.name).stem.replace("-", " ").title()
        programme = request.POST.get("programme") or file_metadata.get("programme", "")
        module = request.POST.get("module") or file_metadata.get("module", "")
        raw_programme_id = request.POST.get("programmeId")
        programme_id = _match_programme_catalogue_id(programme, module, title, raw_programme_id)
        week_value = request.POST.get("week") or request.POST.get("weekNumber") or title
        week_id = request.POST.get("weekId") or _build_week_id(programme_id, week_value)
        supplied_question_count = int(request.POST.get("questions") or 0)
        final_question_count = len(parsed_questions) or question_count or supplied_question_count
        if package_type in {"excel", "csv"} and not parsed_questions:
            valid = False
            message = message or "File uploaded, but no questions were detected. Use columns like Question Title, Option 1-5, and Answer."
        default_question_type = _default_question_type_from_questions(parsed_questions, request.POST.get("questionType") or "single_choice")
        publication_error = intake_error([
            {"text": question.get("text"), "type": question.get("question_type"), "answers": [
                {"text": answer["text"], "isCorrect": answer["is_correct"]}
                for answer in question.get("answers", [])
            ]} for question in parsed_questions
        ]) if parsed_questions or package_type != "scorm" else None
        if publication_error:
            valid = False
            message = publication_error
        if not valid:
            return JsonResponse({"error": message or "Fix the uploaded quiz before saving it."}, status=400)
        try:
            duration = int(request.POST.get("duration") or 60)
        except (TypeError, ValueError):
            return JsonResponse({"error": "Quiz duration must be a whole number of minutes."}, status=400)
        if not 1 <= duration <= 1440:
            return JsonResponse({"error": "Quiz duration must be between 1 and 1440 minutes."}, status=400)

        settings_values = quiz_settings({}, creating=True)

        try:
            _store_question_images(parsed_questions)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)

        with transaction.atomic():
            quiz = QuizPackage.objects.create(
                title=title,
                programme_id=programme_id or "",
                module=module,
                programme=programme,
                version=request.POST.get("version", "v1.0"),
                questions=final_question_count,
                default_question_type=default_question_type,
                assessment_type=_clean_assessment_type(request.POST.get("assessmentType"), "quiz"),
                week_id=week_id,
                status=_clean_quiz_status(request.POST.get("status"), "draft"),
                package_type=package_type,
                uploaded_file=uploaded_file,
                file_name=uploaded_file.name,
                file_size=uploaded_file.size,
                schema_valid=valid,
                validation_message=message,
                author=author,
                duration=duration,
                time_unit="minutes",
                **settings_values,
            )
            _save_questions(quiz, parsed_questions)
        return JsonResponse(_serialize_quiz(_sync_quiz_assignment_count(quiz)), status=201)

    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body"}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({"error": "Quiz details must be an object."}, status=400)
    try:
        settings_values = quiz_settings(payload, creating=True)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    # Empty authoring shells stay drafts; complete initial batches are validated below.
    if _clean_quiz_status(payload.get("status"), "draft") == "published" and "initialQuestions" not in payload:
        return JsonResponse({"error": quiz_publication_error([])}, status=400)

    manual_title = payload.get("title", "Untitled Quiz")
    manual_programme = payload.get("programme", "")
    manual_module = payload.get("module", "")
    raw_manual_programme_id = payload.get("programmeId")
    manual_programme_id = _match_programme_catalogue_id(manual_programme, manual_module, manual_title, raw_manual_programme_id)
    manual_week_value = payload.get("week") or payload.get("weekNumber") or manual_title
    manual_week_id = payload.get("weekId") or _build_week_id(manual_programme_id, manual_week_value)
    manual_question_type = _normalise_question_type(payload.get("questionType") or "single_choice")

    initial = payload.get("initialQuestions")
    prepared = []
    if "initialQuestions" in payload:
        if not isinstance(initial, list) or any(not isinstance(q, dict) for q in initial):
            return JsonResponse({"error": "initialQuestions must be a list of question objects."}, status=400)
        error = intake_error([{**q, "type": _normalise_question_type(q.get("questionType"))} for q in initial])
        if error:
            return JsonResponse({"error": error}, status=400)
        try:
            prepared = _store_question_images([
                {"text": q["text"], "question_type": _normalise_question_type(q.get("questionType")),
                 "image_url": q.get("imageUrl") or "",
                 "explanation": q.get("explanation") or "", "answers": [
                     {"text": a["text"], "is_correct": a["isCorrect"], "sort_order": i}
                     for i, a in enumerate(q["answers"])]} for q in initial])
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        manual_question_type = prepared[0]["question_type"]
    with transaction.atomic():
        quiz = QuizPackage.objects.create(
            title=manual_title,
            programme_id=manual_programme_id or "",
            module=manual_module,
            programme=manual_programme,
            version=payload.get("version", "v1.0"),
            questions=len(initial) if initial is not None else int(payload.get("questions") or 0),
            default_question_type=manual_question_type,
            assessment_type=_clean_assessment_type(payload.get("assessmentType"), "quiz"),
            week_id=manual_week_id,
            status=_clean_quiz_status(payload.get("status"), "draft"),
            published_at=timezone.now() if _clean_quiz_status(payload.get("status"), "draft") == "published" else None,
            package_type=payload.get("packageType", "xml"),
            schema_valid=bool(payload.get("schemaValid", True)),
            author=author,
            **settings_values,
        )
        if prepared:
            _save_questions(quiz, prepared)
    return JsonResponse(_serialize_quiz(_sync_quiz_assignment_count(quiz)), status=201)


@csrf_exempt
@require_http_methods(["POST"])
def create_quiz_with_questions(request):
    """A complete creation request cannot become an empty authoring shell."""
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body"}, status=400)
    if not isinstance(payload, dict) or "initialQuestions" not in payload:
        return JsonResponse({"error": "Provide the complete question list when creating this quiz."}, status=400)
    return quizzes(request)


@csrf_exempt
@require_http_methods(["PATCH", "DELETE"])
def quiz_detail(request, pk):
    try:
        with transaction.atomic():
            return _quiz_detail_locked(request, pk)
    except IntegrityError as exc:
        cause = exc.__cause__
        diag = getattr(cause, 'diag', None)
        if (getattr(cause, 'sqlstate', None) in {'23503', '23001'}
                and getattr(diag, 'schema_name', None) == 'curriculum'
                and getattr(diag, 'table_name', None) == 'quiz_free_component_links'):
            return JsonResponse({'error': 'This quiz has Free Course placements and cannot be deleted.'}, status=409)
        if not is_question_reference_violation(exc):
            raise
        return JsonResponse({"error": "This quiz has learner answers and cannot be deleted."}, status=409)


def _quiz_detail_locked(request, pk):
    _ensure_quiz_assessment_type_column()
    try:
        quiz = QuizPackage.objects.select_for_update().get(pk=pk)
    except QuizPackage.DoesNotExist:
        raise Http404

    if quiz.free_course_week_id:
        return JsonResponse({
            "error": "Canonical Free Course quizzes must be changed from Free Courses authoring.",
            "code": "canonical_free_course_quiz_endpoint_required",
        }, status=409)

    if request.method == "DELETE":
        if referenced_question_ids(QuizQuestion.objects.filter(quiz_id=quiz.id), lock=True):
            return JsonResponse({"error": "This quiz has learner answers and cannot be deleted."}, status=409)
        quiz.delete()
        return JsonResponse({"deleted": True})

    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body"}, status=400)

    if not isinstance(payload, dict):
        return JsonResponse({"error": "A quiz object is required."}, status=400)
    if "author" in payload and payload["author"] != quiz.author:
        return JsonResponse({"error": "The quiz author is its original creator and cannot be changed.",
                             "code": "quiz_author_read_only"}, status=400)

    try:
        settings_values = quiz_settings(payload)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    if "status" in payload:
        status = _clean_quiz_status(payload["status"], "")
        if not status:
            return JsonResponse({"error": "Unsupported quiz status"}, status=400)
        if status == "published":
            questions = QuizQuestion.objects.filter(quiz_id=quiz.id, is_archived=False).prefetch_related("answers")
            prepared = [_question_key_payload(question) for question in questions]
            # Standalone SCORM content keeps its existing launch workflow.
            error = quiz_publication_error(prepared) if prepared or quiz.package_type != "scorm" else None
            if error:
                return JsonResponse({"error": error}, status=400)
        quiz.status = status

    for field in ["title", "module", "programme", "version"]:
        if field in payload:
            setattr(quiz, field, payload[field])
    for attr, value in settings_values.items():
        setattr(quiz, attr, value)
    if "questionType" in payload:
        quiz.default_question_type = payload["questionType"] or "single_choice"
    if "assessmentType" in payload:
        quiz.assessment_type = _clean_assessment_type(payload["assessmentType"], quiz.assessment_type or "quiz")
    if "programmeId" in payload:
        quiz.programme_id = _match_programme_catalogue_id(quiz.programme, quiz.module, quiz.title, payload["programmeId"]) or ""
    if "weekId" in payload:
        quiz.week_id = payload["weekId"] or ""
    elif any(field in payload for field in ["week", "weekNumber", "title", "programmeId", "programme", "module"]):
        quiz.week_id = _build_week_id(quiz.programme_id, payload.get("week") or payload.get("weekNumber") or quiz.title)
    # questions, mappedComponents and linkedCourses are server-derived counts;
    # a client value is ignored so the stored numbers cannot be overwritten.
    if "schemaValid" in payload:
        quiz.schema_valid = bool(payload["schemaValid"])
    if quiz.status == "published" and not quiz.published_at:
        quiz.published_at = timezone.now()
    quiz.save()
    return JsonResponse(_serialize_quiz(quiz))


def _quiz_preview_payload(quiz, include_archived=False):
    return quiz_editor.quiz_preview_payload(quiz, include_archived, serialize=_serialize_quiz)


@require_http_methods(["GET"])
def quiz_preview(request, pk):
    _ensure_quiz_assessment_type_column()
    try:
        quiz = QuizPackage.objects.get(pk=pk)
    except QuizPackage.DoesNotExist:
        raise Http404

    return JsonResponse(_quiz_preview_payload(quiz))
