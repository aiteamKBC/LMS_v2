"""Quiz question editing: the read and save behind the quiz question editor.

Owned by quiz_api. quiz_api.views keeps its HTTP endpoint and thin wrappers over
these functions; other apps (Free Course authoring) call this module, never the
views facade.
"""
import json

from django.db import transaction
from django.http import Http404, JsonResponse
from django.utils import timezone

from curriculum_api import schema_gate as curriculum_schema_gate

from .answer_keys import choice_key_error, quiz_publication_error
from .history import referenced_question_ids
from .key_readiness import quiz_requires_valid_key
from .models import QuizAnswer, QuizPackage, QuizQuestion
from .question_images import store_question_image, stored_answer_text
from .quiz_payloads import serialize_quiz


def require_quizzes_table():
    """Verify the quizzes table exists. Read-only and memoised by the gate.

    Schema is migration-owned. This used to provision columns and run
    programme_id backfills (some through the retired Training_plan table) from
    request paths; that DDL is gone, so a missing schema is reported as
    SchemaNotProvisioned instead of being silently re-created.
    """
    curriculum_schema_gate.require_tables('quizzes')


def quiz_preview_payload(quiz, include_archived=False, *, serialize=None):
    """The quiz with its questions and answers, as the editor reads it."""
    questions = []
    queryset = QuizQuestion.objects.filter(quiz_id=quiz.id)
    if not include_archived:
        queryset = queryset.filter(is_archived=False)
    for question in queryset.prefetch_related("answers"):
        questions.append({
            "id": question.id,
            "text": question.question_text,
            "questionType": question.question_type,
            "imageUrl": question.image_url,
            "explanation": question.explanation,
            "isArchived": question.is_archived,
            "answers": [
                {
                    "id": answer.id,
                    "text": answer.answer_text,
                    "isCorrect": answer.is_correct,
                }
                for answer in question.answers.all()
            ],
        })

    return {
        "quiz": (serialize or serialize_quiz)(quiz),
        "questions": questions,
    }


def question_key_payload(question):
    """The parts of a question its answer-key rules read."""
    return {
        "type": question.question_type,
        "isArchived": question.is_archived,
        "answers": [{"text": answer.answer_text, "isCorrect": answer.is_correct}
                    for answer in question.answers.all()],
    }


def quiz_questions_locked(request, pk, *, ensure_schema=None, preview=None, requires_key=None,
                          update_answers=None, referenced=None):
    """Read (GET) or save (POST/PATCH) a quiz's questions; the caller owns the transaction.

    The keyword hooks let quiz_api.views pass its own names so existing patches
    on that module still reach this code; other callers use the defaults.
    """
    ensure_schema = ensure_schema or require_quizzes_table
    preview = preview or quiz_preview_payload
    requires_key = requires_key or quiz_requires_valid_key
    update_answers = update_answers or update_question_answers
    referenced = referenced or referenced_question_ids
    ensure_schema()
    if request.method not in {"GET", "POST", "PATCH"}:
        return JsonResponse({"error": "Method not allowed"}, status=405)

    try:
        quiz_manager = QuizPackage.objects if request.method == "GET" else QuizPackage.objects.select_for_update()
        quiz = quiz_manager.get(pk=pk)
    except QuizPackage.DoesNotExist:
        raise Http404

    if request.method != "GET" and quiz.free_course_week_id and not getattr(request, "_canonical_free_course_quiz", False):
        return JsonResponse({
            "error": "Canonical Free Course quizzes must be changed from Free Courses authoring.",
            "code": "canonical_free_course_quiz_endpoint_required",
        }, status=409)

    if request.method == "GET":
        return JsonResponse(preview(quiz, include_archived=True))

    try:
        payload = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body"}, status=400)

    questions = payload.get("questions", [])
    if not isinstance(questions, list):
        return JsonResponse({"error": "questions must be a list"}, status=400)

    # Validate the complete batch before changing any questions or answers.
    for index, question in enumerate(questions, start=1):
        if not isinstance(question, dict):
            return JsonResponse({"error": "Each question must be an object"}, status=400)
        try:
            if "imageUrl" in question:
                question["imageUrl"] = store_question_image(question["imageUrl"])
            # Stored before answers are matched to existing rows, so an
            # unchanged picture re-sent inline still finds its answer (same
            # bytes, same URL) and keeps the identity past attempts use.
            for answer in question.get("answers") or []:
                if isinstance(answer, dict) and isinstance(answer.get("text"), str):
                    answer["text"] = stored_answer_text(answer["text"])
        except ValueError as exc:
            return JsonResponse({"error": f"Question {index}: {exc}"}, status=400)

    requires_key = requires_key(quiz)
    existing_questions = {
        question.id: question
        for question in QuizQuestion.objects.filter(quiz_id=quiz.id).prefetch_related("answers")
    }
    for index, question in enumerate(questions, 1):
        existing = existing_questions.get(question.get("id"))
        if "answers" not in question and "questionType" not in question:
            continue
        answers = question.get("answers")
        if answers is None:
            answers = [{"text": a.answer_text, "isCorrect": a.is_correct} for a in existing.answers.all()] if existing else []
        if not isinstance(answers, list) or any(not isinstance(a, dict) for a in answers):
            return JsonResponse({"error": f"Question {index}: answers must be a list of objects."}, status=400)
        error = choice_key_error(
            question.get("questionType") or (existing.question_type if existing else quiz.default_question_type),
            [answer for answer in answers if str(answer.get("text") or "").strip()],
            strict_duplicates=True, require_key=requires_key and not question.get("isArchived", getattr(existing, "is_archived", False)),
        )
        if error:
            return JsonResponse({"error": f"Question {index}: {error}"}, status=400)
    remove_missing = bool(payload.get("removeMissing"))
    if remove_missing and len(questions) == 1 and len(existing_questions) > 1:
        return JsonResponse({
            "error": "Refusing to replace a multi-question quiz with one question. Reload the editor and try again.",
        }, status=409)

    if requires_key:
        effective = {qid: question_key_payload(q) for qid, q in existing_questions.items()}
        submitted = []
        for question in questions:
            candidate = dict(effective.get(question.get("id"), {"type": quiz.default_question_type, "answers": []}))
            if "questionType" in question:
                candidate["type"] = question["questionType"] or quiz.default_question_type
            if "answers" in question and question["answers"] is not None:
                candidate["answers"] = [a for a in question["answers"] if str(a.get("text") or "").strip()]
            if "isArchived" in question:
                candidate["isArchived"] = bool(question["isArchived"])
            effective.pop(question.get("id"), None)
            submitted.append(candidate)
        error = quiz_publication_error(submitted + ([] if remove_missing else list(effective.values())))
        if error:
            return JsonResponse({"error": error}, status=400)

    seen_question_ids = set()
    with transaction.atomic():
        for question_index, question in enumerate(questions):
            question_id = question.get("id")
            question_record = existing_questions.get(question_id)
            replace_answers = True
            if question_record:
                question_record.sort_order = question_index
                update_fields = ["sort_order", "updated_at"]
                if "text" in question:
                    question_record.question_text = question["text"].strip() or "Untitled question"
                    update_fields.append("question_text")
                if "questionType" in question:
                    question_record.question_type = question["questionType"] or quiz.default_question_type
                    update_fields.append("question_type")
                if "explanation" in question:
                    question_record.explanation = question["explanation"]
                    update_fields.append("explanation")
                if "isArchived" in question:
                    question_record.is_archived = bool(question["isArchived"])
                    update_fields.append("is_archived")
                if "imageUrl" in question:
                    question_record.image_url = question["imageUrl"]
                    update_fields.append("image_url")
                question_record.save(update_fields=update_fields)
                # An image-only edit must keep answer identities used by past attempts.
                existing_answers = list(question_record.answers.all())
                submitted_answers = question.get("answers")
                replace_answers = submitted_answers is not None and [
                    (answer.id, answer.answer_text, answer.is_correct)
                    for answer in existing_answers
                ] != [
                    (answer.get("id"), answer.get("text", "").strip(), bool(answer.get("isCorrect")))
                    for answer in submitted_answers
                    if answer.get("text", "").strip()
                ]
                seen_question_ids.add(question_record.id)
            else:
                question_record = QuizQuestion.objects.create(
                    quiz=quiz,
                    question_text=question.get("text", "").strip() or "Untitled question",
                    image_url=question.get("imageUrl", ""),
                    question_type=question.get("questionType") or quiz.default_question_type,
                    explanation=question.get("explanation", ""),
                    is_archived=bool(question.get("isArchived")),
                    sort_order=question_index,
                )
                seen_question_ids.add(question_record.id)

            if replace_answers:
                update_answers(question_record, question.get("answers", []), existing_answers if question_id in existing_questions else [])

        if remove_missing:
            missing = QuizQuestion.objects.filter(quiz_id=quiz.id).exclude(id__in=seen_question_ids)
            referenced = referenced(missing, lock=True)
            missing.filter(id__in=referenced).update(is_archived=True, updated_at=timezone.now())
            missing.exclude(id__in=referenced).delete()
        else:
            next_order = len(questions)
            for existing_id, existing_question in existing_questions.items():
                if existing_id in seen_question_ids:
                    continue
                existing_question.sort_order = next_order
                existing_question.save(update_fields=["sort_order", "updated_at"])
                next_order += 1

        quiz.questions = QuizQuestion.objects.filter(quiz_id=quiz.id, is_archived=False).count()
        quiz.save(update_fields=["questions", "updated_at"])

    quiz.refresh_from_db()
    return JsonResponse(preview(quiz))


def update_question_answers(question, answers, existing):
    """Preserve IDs for unchanged options, including clients omitting IDs.

    A changed label receives a new ID so an in-flight submission cannot silently
    refer to a different answer. Answer keys and positions update in place.
    """
    remaining = {answer.id: answer for answer in existing}
    for index, answer in enumerate(answers):
        text = answer.get("text", "").strip()
        if not text:
            continue
        record = remaining.get(answer.get("id"))
        if record is not None and record.answer_text != text:
            record = None
        if record is None:
            matches = [item for item in remaining.values() if item.answer_text == text]
            record = matches[0] if len(matches) == 1 else None
        if record is None:
            QuizAnswer.objects.create(question=question, answer_text=text, is_correct=bool(answer.get("isCorrect")), sort_order=index)
        else:
            remaining.pop(record.id)
            record.is_correct = bool(answer.get("isCorrect"))
            record.sort_order = index
            record.save(update_fields=["is_correct", "sort_order", "updated_at"])
    if remaining:
        question.answers.filter(id__in=list(remaining)).delete()
