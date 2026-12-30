"""Quiz downloads (CSV, XML, SCORM) and the SCORM launch endpoint.

Moved from quiz_api/views.py unchanged; views re-exports every name, so urls and
patches on quiz_api.views keep working.
"""
import csv
import html
import io
import json
import mimetypes
import zipfile
from posixpath import normpath
from urllib.parse import quote
from xml.etree import ElementTree

from django.http import FileResponse, Http404, HttpResponse, HttpResponseRedirect
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_http_methods
from quiz_api.export.domain.file_names import _safe_download_name
from quiz_api.export.infrastructure.question_export import _export_questions
from quiz_api.models import QuizPackage, QuizQuestion
from quiz_api.question_editor import require_quizzes_table as _ensure_quiz_assessment_type_column
from quiz_api.question_import.domain.scorm_paths import _normalise_scorm_zip_path
from quiz_api.question_import.infrastructure.scorm_storage import (
    _ensure_scorm_extracted,
    _safe_scorm_member_path,
    _scorm_uploaded_file_readable,
)


def _quiz_csv_response(quiz):
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "question_number",
        "question_type",
        "question",
        "option_a",
        "option_b",
        "option_c",
        "option_d",
        "option_e",
        "correct_answer",
        "feedback",
        "programme",
        "module",
    ])

    for index, question in enumerate(_export_questions(quiz), start=1):
        answers = list(question.answers.all())
        option_texts = [answer.answer_text for answer in answers[:5]]
        option_texts += [""] * (5 - len(option_texts))
        correct_letters = [
            chr(65 + answer_index)
            for answer_index, answer in enumerate(answers[:5])
            if answer.is_correct
        ]
        writer.writerow([
            index,
            question.question_type,
            question.question_text,
            *option_texts[:5],
            ",".join(correct_letters),
            question.explanation,
            quiz.programme,
            quiz.module,
        ])

    response = HttpResponse(output.getvalue(), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{_safe_download_name(quiz, "csv")}"'
    return response


def _quiz_xml_response(quiz):
    root = ElementTree.Element("quiz", {
        "id": str(quiz.id),
        "version": quiz.version or "v1.0",
        "status": quiz.status,
    })
    metadata = ElementTree.SubElement(root, "metadata")
    for tag, value in [
        ("title", quiz.title),
        ("module", quiz.module),
        ("programme", quiz.programme),
        ("package_type", quiz.package_type),
    ]:
        ElementTree.SubElement(metadata, tag).text = value or ""

    questions_node = ElementTree.SubElement(root, "questions", {
        "count": str(QuizQuestion.objects.filter(quiz_id=quiz.id, is_archived=False).count())
    })
    for index, question in enumerate(_export_questions(quiz), start=1):
        question_node = ElementTree.SubElement(questions_node, "question", {
            "id": str(question.id),
            "number": str(index),
            "type": question.question_type,
            "points": str(question.points),
        })
        ElementTree.SubElement(question_node, "text").text = question.question_text
        answers_node = ElementTree.SubElement(question_node, "answers")
        for answer_index, answer in enumerate(question.answers.all(), start=1):
            answer_node = ElementTree.SubElement(answers_node, "answer", {
                "id": str(answer.id),
                "letter": chr(64 + answer_index),
                "correct": "true" if answer.is_correct else "false",
            })
            answer_node.text = answer.answer_text
        ElementTree.SubElement(question_node, "feedback").text = question.explanation or ""

    content = ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)
    response = HttpResponse(content, content_type="application/xml; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{_safe_download_name(quiz, "xml")}"'
    return response


def _scorm_index_html(quiz):
    questions = [
        {
            "text": question.question_text,
            "type": question.question_type,
            "feedback": question.explanation,
            "answers": [
                {"text": answer.answer_text, "isCorrect": answer.is_correct}
                for answer in question.answers.all()
            ],
        }
        for question in _export_questions(quiz)
    ]
    quiz_payload = json.dumps({
        "title": quiz.title,
        "programme": quiz.programme,
        "module": quiz.module,
        "questions": questions,
    })
    safe_title = html.escape(quiz.title or "SCORM preview")
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title}</title>
  <style>
    body {{ margin: 0; font-family: Arial, sans-serif; background: #f8fafc; color: #0f172a; }}
    main {{ max-width: 920px; margin: 0 auto; padding: 32px 20px; }}
    .card {{ background: #fff; border: 1px solid #dbe3ee; border-radius: 18px; padding: 24px; margin-bottom: 18px; }}
    .answer {{ border: 1px solid #dbe3ee; border-radius: 12px; padding: 12px 14px; margin-top: 10px; }}
    .correct {{ border-color: #34d399; background: #ecfdf5; color: #047857; }}
    .feedback {{ margin-top: 14px; border: 1px solid #ddd2ff; background: #fbf9ff; border-radius: 12px; padding: 12px; color: #3f2f73; }}
  </style>
</head>
<body>
  <main id="app"></main>
  <script>
    const quiz = {quiz_payload};
    const app = document.getElementById('app');
    app.innerHTML = `<h1>${{quiz.title}}</h1><p>${{quiz.questions.length}} questions - ${{quiz.programme || ''}}</p>` +
      quiz.questions.map((question, index) => `
        <section class="card">
          <h2>${{index + 1}}. ${{question.text}}</h2>
          ${{question.answers.map((answer, answerIndex) => `
            <div class="answer ${{answer.isCorrect ? 'correct' : ''}}">
              <strong>${{String.fromCharCode(65 + answerIndex)}}.</strong> ${{answer.text}}
              ${{answer.isCorrect ? '<strong style="float:right">Correct</strong>' : ''}}
            </div>
          `).join('')}}
          ${{question.feedback ? `<div class="feedback"><strong>Feedback</strong><br>${{question.feedback}}</div>` : ''}}
        </section>
      `).join('');
  </script>
</body>
</html>
"""


def _quiz_scorm_response(quiz):
    if _scorm_uploaded_file_readable(quiz):
        filename = quiz.file_name or _safe_download_name(quiz, "zip")
        if not filename.lower().endswith(".zip"):
            filename = _safe_download_name(quiz, "zip")
        return FileResponse(quiz.uploaded_file.open("rb"), as_attachment=True, filename=filename)

    index_html = _scorm_index_html(quiz)
    manifest = f"""<?xml version="1.0" encoding="UTF-8"?>
<manifest identifier="quiz-{quiz.id}" version="1.2"
  xmlns="http://www.imsproject.org/xsd/imscp_rootv1p1p2"
  xmlns:adlcp="http://www.adlnet.org/xsd/adlcp_rootv1p2">
  <metadata>
    <schema>ADL SCORM</schema>
    <schemaversion>1.2</schemaversion>
  </metadata>
  <organizations default="org-{quiz.id}">
    <organization identifier="org-{quiz.id}">
      <title>{quiz.title}</title>
      <item identifier="item-{quiz.id}" identifierref="res-{quiz.id}">
        <title>{quiz.title}</title>
      </item>
    </organization>
  </organizations>
  <resources>
    <resource identifier="res-{quiz.id}" type="webcontent" adlcp:scormtype="sco" href="index.html">
      <file href="index.html" />
    </resource>
  </resources>
</manifest>
"""
    archive = io.BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as package:
        package.writestr("imsmanifest.xml", manifest)
        package.writestr("index.html", index_html)
    archive.seek(0)

    response = HttpResponse(archive.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{_safe_download_name(quiz, "zip")}"'
    return response


@require_http_methods(["GET"])
def quiz_download(request, pk):
    _ensure_quiz_assessment_type_column()
    try:
        quiz = QuizPackage.objects.get(pk=pk)
    except QuizPackage.DoesNotExist:
        raise Http404

    package_type = (quiz.package_type or "xml").lower()
    if package_type == "scorm":
        return _quiz_scorm_response(quiz)
    if package_type in {"csv", "excel"}:
        return _quiz_csv_response(quiz)
    return _quiz_xml_response(quiz)


@require_http_methods(["GET"])
@xframe_options_sameorigin
def quiz_scorm_launch(request, pk, asset_path=""):
    _ensure_quiz_assessment_type_column()
    try:
        quiz = QuizPackage.objects.get(pk=pk)
    except QuizPackage.DoesNotExist:
        raise Http404

    if quiz.package_type != "scorm":
        raise Http404

    # No real package on disk (or it never uploaded): serve a generated preview
    # built from the quiz's saved questions instead of returning a 500/404 that
    # the browser renders as an empty, broken iframe.
    if not _scorm_uploaded_file_readable(quiz):
        if asset_path and normpath(asset_path.replace("\\", "/")).lstrip("/") not in ("", ".", "index.html"):
            raise Http404
        return HttpResponse(_scorm_index_html(quiz), content_type="text/html; charset=utf-8")

    destination, launch_path = _ensure_scorm_extracted(quiz)
    requested_path = asset_path or launch_path
    if not asset_path:
        cleaned_launch_path = _normalise_scorm_zip_path(launch_path)
        if not cleaned_launch_path:
            raise Http404
        return HttpResponseRedirect(
            request.build_absolute_uri(
                f"/quiz_api/quizzes/{quiz.id}/scorm/{quote(cleaned_launch_path)}"
            )
        )

    target = _safe_scorm_member_path(destination, requested_path)
    if target is None or not target.is_file():
        raise Http404

    content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    return FileResponse(target.open("rb"), content_type=content_type)
