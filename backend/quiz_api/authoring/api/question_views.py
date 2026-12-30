"""Question bank, add-to-quiz and question editing endpoints.

Moved from quiz_api/views.py unchanged; views re-exports every name.
"""
import json
import logging

from django.db import IntegrityError, transaction
from django.db.models import Max
from django.http import Http404, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from quiz_api import question_editor as quiz_editor
from quiz_api.answer_keys import quiz_publication_error
from quiz_api.authoring.api.quiz_views import _quiz_preview_payload
from quiz_api.history import is_question_reference_violation, referenced_question_ids
from quiz_api.key_readiness import quiz_requires_valid_key
from quiz_api.models import QuizAnswer, QuizPackage, QuizQuestion
from quiz_api.placement.infrastructure.programmes import _training_plan_programmes
from quiz_api.question_editor import question_key_payload as _question_key_payload
from quiz_api.question_editor import require_quizzes_table as _ensure_quiz_assessment_type_column
from quiz_api.question_editor import update_question_answers as _update_question_answers
from quiz_api.quiz_payloads import serialize_quiz as _serialize_quiz

logger = logging.getLogger('quiz_api.views')


@require_http_methods(["GET"])
def question_bank(request):
    _ensure_quiz_assessment_type_column()
    if 'page' in request.GET:
        from quiz_api.question_bank import question_bank_page
        return question_bank_page(request, _training_plan_programmes())
    selected_programme = request.GET.get("programme", "all").strip()
    query = request.GET.get("search", "").strip()
    base_queryset = (
        QuizQuestion.objects
        .filter(is_archived=False)
        .exclude(quiz__status="trash")
        .select_related("quiz")
        .prefetch_related("answers")
    )
    if query:
        base_queryset = base_queryset.filter(question_text__icontains=query)

    programme_stats = {}
    for programme in _training_plan_programmes():
        programme_stats[programme["name"]] = {
            "name": programme["name"],
            "questionCount": 0,
            "quizCount": 0,
            "moduleRows": programme.get("moduleRows", programme.get("moduleCount", 0)),
            "trainingPlanRows": programme.get("trainingPlanRows", 0),
        }

    all_questions = list(
        base_queryset.order_by("quiz__programme_id", "quiz__module", "quiz__title", "sort_order", "id")
    )
    available_quizzes = list(QuizPackage.objects.exclude(status="trash").order_by("programme_id", "title"))
    def resolve_programme(quiz):
        if quiz.programme:
            return quiz.programme, quiz.programme
        if quiz.programme_id:
            return quiz.programme_id, quiz.programme_id
        return "__unassigned__", "Unassigned"

    quiz_ids_by_programme = {}
    question_programme_info = {}
    question_usage_by_signature = {}
    for question in all_questions:
        key, programme_name = resolve_programme(question.quiz)
        question_programme_info[question.id] = (key, programme_name)
        if key not in programme_stats:
            programme_stats[key] = {
                "name": programme_name,
                "questionCount": 0,
                "quizCount": 0,
                "moduleRows": 0,
                "trainingPlanRows": 0,
            }
        programme_stats[key]["questionCount"] += 1
        quiz_ids_by_programme.setdefault(key, set()).add(question.quiz_id)
        signature = (
            key,
            question.question_type,
            " ".join((question.question_text or "").split()).strip().lower(),
            question.image_url,
        )
        linked_quizzes = question_usage_by_signature.setdefault(signature, {})
        linked_quizzes[question.quiz_id] = {
            "id": question.quiz_id,
            "title": question.quiz.title,
            "module": question.quiz.module,
            "status": question.quiz.status,
        }

    questions = []
    for question in all_questions:
        key, programme_name = question_programme_info[question.id]

        if selected_programme != "all" and selected_programme != key:
            continue

        signature = (
            key,
            question.question_type,
            " ".join((question.question_text or "").split()).strip().lower(),
            question.image_url,
        )

        questions.append({
            "id": question.id,
            "text": question.question_text,
            "questionType": question.question_type,
            "imageUrl": question.image_url,
            "explanation": question.explanation,
            "programme": programme_name,
            "programmeKey": key,
            "module": question.quiz.module,
            "quizId": question.quiz_id,
            "quizTitle": question.quiz.title,
            "quizStatus": question.quiz.status,
            "linkedQuizzes": list(question_usage_by_signature.get(signature, {}).values()),
            "answers": [
                {
                    "id": answer.id,
                    "text": answer.answer_text,
                    "isCorrect": answer.is_correct,
                }
                for answer in question.answers.all()
            ],
        })

    for key, quiz_ids in quiz_ids_by_programme.items():
        programme_stats[key]["quizCount"] = len(quiz_ids)

    quizzes = []
    for quiz in available_quizzes:
        key, programme_name = resolve_programme(quiz)
        quizzes.append({
            "id": quiz.id,
            "title": quiz.title,
            "module": quiz.module,
            "programme": programme_name,
            "programmeKey": key,
            "questions": quiz.questions,
            "status": quiz.status,
        })

    programmes = sorted(
        programme_stats.values(),
        key=lambda item: (item["name"] == "Unassigned", item["name"].lower()),
    )
    return JsonResponse({
        "programmes": programmes,
        "questions": questions,
        "quizzes": quizzes,
        "totalQuestions": sum(programme["questionCount"] for programme in programmes),
    })


@csrf_exempt
@require_http_methods(["POST"])
def add_question_to_quiz(request, question_id):
    _ensure_quiz_assessment_type_column()
    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body"}, status=400)

    target_quiz_id = payload.get("quizId")
    if not target_quiz_id:
        return JsonResponse({"error": "quizId is required"}, status=400)

    try:
        source_question = QuizQuestion.objects.select_related("quiz").prefetch_related("answers").get(pk=question_id)
    except QuizQuestion.DoesNotExist:
        raise Http404

    with transaction.atomic():
        try:
            target_quiz = QuizPackage.objects.select_for_update().get(pk=target_quiz_id)
        except QuizPackage.DoesNotExist:
            return JsonResponse({"error": "Target quiz not found"}, status=404)

        if quiz_requires_valid_key(target_quiz):
            existing = QuizQuestion.objects.filter(quiz_id=target_quiz.id, is_archived=False).prefetch_related("answers")
            candidate = _question_key_payload(source_question)
            candidate["isArchived"] = False
            error = quiz_publication_error([*(_question_key_payload(q) for q in existing), candidate])
            if error:
                return JsonResponse({"error": error}, status=400)

        next_sort_order = (
            QuizQuestion.objects
            .filter(quiz=target_quiz)
            .aggregate(max_order=Max("sort_order"))
            .get("max_order")
        )
        next_sort_order = 0 if next_sort_order is None else next_sort_order + 1

        new_question = QuizQuestion.objects.create(
            quiz=target_quiz,
            question_text=source_question.question_text,
            image_url=source_question.image_url,
            question_type=source_question.question_type,
            points=source_question.points,
            sort_order=next_sort_order,
            explanation=source_question.explanation,
            is_archived=False,
        )
        for answer in source_question.answers.all():
            QuizAnswer.objects.create(
                question=new_question,
                answer_text=answer.answer_text,
                is_correct=answer.is_correct,
                sort_order=answer.sort_order,
            )

        target_quiz.questions = QuizQuestion.objects.filter(quiz=target_quiz, is_archived=False).count()
        target_quiz.save(update_fields=["questions", "updated_at"])

    target_quiz.refresh_from_db()
    return JsonResponse({
        "question": {
            "id": new_question.id,
            "text": new_question.question_text,
            "quizId": target_quiz.id,
            "quizTitle": target_quiz.title,
        },
        "quiz": _serialize_quiz(target_quiz),
    }, status=201)


@csrf_exempt
def quiz_questions(request, pk):
    if request.method == "GET":
        return _quiz_questions_locked(request, pk)
    try:
        with transaction.atomic():
            return _quiz_questions_locked(request, pk)
    except IntegrityError as exc:
        if not is_question_reference_violation(exc):
            raise
        return JsonResponse({"error": "A question now has learner answers. Reload the editor and try again."}, status=409)


def _quiz_questions_locked(request, pk):
    """Through this module, so patches on its names still reach the editor."""
    return quiz_editor.quiz_questions_locked(
        request, pk, ensure_schema=_ensure_quiz_assessment_type_column, preview=_quiz_preview_payload,
        requires_key=quiz_requires_valid_key, update_answers=_update_question_answers,
        referenced=referenced_question_ids)
