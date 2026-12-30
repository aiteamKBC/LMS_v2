import json
import base64
import logging
import re
import zipfile
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction  # noqa: F401 - tests read views.connection, views.transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from .models import QuizAnswer, QuizPackage, QuizQuestion  # noqa: F401 - tests read views.QuizAnswer, views.QuizQuestion
from .key_readiness import quiz_requires_valid_key  # noqa: F401 - tests read views.quiz_requires_valid_key
from .intake import InvalidQuizIntake, intake_error
from .history import referenced_question_ids  # noqa: F401 - tests read views.referenced_question_ids
from .question_types import AI_GENERATION_QUESTION_TYPES
from .question_editor import require_quizzes_table as _ensure_quiz_assessment_type_column  # noqa: F401 - tests read views._ensure_quiz_assessment_type_column
from .question_editor import update_question_answers as _update_question_answers  # noqa: F401 - tests read views._update_question_answers
from .quiz_payloads import serialize_quiz as _serialize_quiz  # noqa: F401 - tests read views._serialize_quiz
from learner_api.models import LearnerProfile  # noqa: F401 - tests patch views.LearnerProfile
from login.sessions import authenticate_request  # noqa: F401 - tests read views.authenticate_request
from quiz_api.question_import.domain.question_parsing import (  # noqa: F401 - views stays the patch point
    _clean_csv_text,
    _correct_answer_index,
    _csv_truthy,
    _decode_uploaded_text,
    _extract_csv_questions,
    _extract_json_object_from_javascript,
    _normalise_correct_answer,
    _package_type_from_extension,
    _parse_questions_from_course_data,
    _parse_questions_from_text,
    _parse_questions_from_xml,
    _question_from_parts,
)
from quiz_api.question_import.domain.scorm_paths import (  # noqa: F401 - views stays the patch point
    _normalise_scorm_zip_path,
)
from quiz_api.question_import.infrastructure.package_files import (  # noqa: F401 - views stays the patch point
    _extract_excel_questions,
    _extract_questions_from_upload,
    _validate_scorm,
    _validate_xml,
)
from quiz_api.question_import.infrastructure.scorm_storage import (  # noqa: F401 - views stays the patch point
    _ensure_scorm_extracted,
    _manifest_launch_path,
    _safe_scorm_member_path,
    _scorm_uploaded_file_readable,
)
from quiz_api.question_import.infrastructure.question_store import (  # noqa: F401 - views stays the patch point
    _save_questions,
    _store_question_images,
)
from quiz_api.export.domain.file_names import (  # noqa: F401 - views stays the patch point
    _safe_download_name,
)
from quiz_api.export.infrastructure.question_export import (  # noqa: F401 - views stays the patch point
    _export_questions,
)
from quiz_api.export.api.downloads import (  # noqa: F401 - views stays the patch point
    _quiz_csv_response,
    _quiz_scorm_response,
    _quiz_xml_response,
    _scorm_index_html,
    quiz_download,
    quiz_scorm_launch,
)
from quiz_api.attempts.domain.grades import (  # noqa: F401 - views stays the patch point
    _answer_label,
    _attempt_sort_key,
    _format_grade,
    _parse_grade_percent,
    _serialize_attempt_for_student,
)
from quiz_api.attempts.infrastructure.question_lookup import (  # noqa: F401 - views stays the patch point
    _quiz_question_lookup,
)
from quiz_api.attempts.api.student_attempts import (  # noqa: F401 - views stays the patch point
    quiz_students,
)
from quiz_api.placement.infrastructure.curriculum_schema import (  # noqa: F401 - views stays the patch point
    _COLUMN_EXISTS_CACHE,
    _COLUMN_TYPE_CACHE,
    _TABLE_EXISTS_CACHE,
    _curriculum_column_exists,
    _curriculum_column_type,
    _curriculum_table_exists,
    _curriculum_table_name,
    _first_existing_curriculum_table,
    _quote_ident,
)
from quiz_api.placement.domain.placement_values import (  # noqa: F401 - views stays the patch point
    _build_week_id,
    _distinct_assignment_group_count,
    _distinct_group_count,
    _format_module_week_label,
    _infer_quiz_component_link_ids,
    _infer_quiz_module_link_ids,
    _is_int_like,
    _is_placeholder_training_value,
    _program_candidates,
    _settings_link,
    _week_number_from_value,
)
from quiz_api.authoring.domain.quiz_values import (  # noqa: F401 - views stays the patch point
    ASSESSMENT_TYPES,
    QUIZ_STATUSES,
    _clean_assessment_type,
    _clean_quiz_status,
)
from quiz_api.placement.infrastructure.programmes import (  # noqa: F401 - views stays the patch point
    _authoring_programme_map,
    _authoring_programmes,
    _match_programme_catalogue_id,
    _training_plan_programme_for_id,
    _training_plan_programmes,
)
from quiz_api.placement.infrastructure.links import (  # noqa: F401 - views stays the patch point
    _ensure_quiz_component_links_table,
    _ensure_quiz_course_links_table,
    _quiz_component_link_ids,
    _quiz_component_links,
    _quiz_course_link_ids,
    _quiz_course_link_rows,
)
from quiz_api.placement.infrastructure.options import (  # noqa: F401 - views stays the patch point
    _linked_component_module_ids_for_quiz,
    _merge_quiz_component_options,
    _quiz_component_options,
    _quiz_module_options,
    _quiz_module_week_options,
    _quiz_week_template_options,
)
from quiz_api.placement.application.assignment_counts import (  # noqa: F401 - views stays the patch point
    _selected_quiz_module_link_assignments,
    _selected_quiz_module_link_ids,
    _sync_quiz_assignment_count,
    _sync_quiz_assignment_counts,
)
from quiz_api.placement.api.training_plan_options import (  # noqa: F401 - views stays the patch point
    training_plan_options,
)
from quiz_api.placement.api.course_links import (  # noqa: F401 - views stays the patch point
    quiz_course_links,
)
from quiz_api.ai_generation.domain.question_drafts import (  # noqa: F401 - views stays the patch point
    _normalise_generated_questions,
    _question_allocation_instruction,
    _source_file_names_from_text,
)
from quiz_api.authoring.domain.list_fields import (  # noqa: F401 - views stays the patch point
    QUIZ_PICKER_FIELDS,
    _default_question_type_from_questions,
)
from quiz_api.authoring.infrastructure.quiz_listing import (  # noqa: F401 - views stays the patch point
    _quiz_creation_author,
    _quiz_list_page,
)
from quiz_api.authoring.api.quiz_views import (  # noqa: F401 - views stays the patch point
    _quiz_detail_locked,
    _quiz_preview_payload,
    create_quiz_with_questions,
    quiz_detail,
    quiz_preview,
    quizzes,
)
from quiz_api.authoring.api.question_views import (  # noqa: F401 - views stays the patch point
    _quiz_questions_locked,
    add_question_to_quiz,
    question_bank,
    quiz_questions,
)

logger = logging.getLogger(__name__)

AI_GENERATION_MAX_FILE_SIZE = 50 * 1024 * 1024
AI_GENERATION_MAX_CONTENT_CHARS = 60000
AI_GENERATION_MAX_OCR_PDF_PAGES = 24
AI_GENERATION_OCR_PAGE_BATCH_SIZE = 4
AI_GENERATION_TEXT_EXTENSIONS = {".txt", ".md", ".csv", ".xml", ".html", ".htm", ".json"}


def _extract_text_for_ai(uploaded_file):
    if not uploaded_file:
        return ""
    if uploaded_file.size > AI_GENERATION_MAX_FILE_SIZE:
        raise ValueError("File is too large for question generation. Upload a file under 50 MB.")

    extension = Path(uploaded_file.name).suffix.lower()
    uploaded_file.seek(0)

    if extension in AI_GENERATION_TEXT_EXTENSIONS:
        return uploaded_file.read().decode("utf-8-sig", errors="replace")

    if extension in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        workbook = load_workbook(uploaded_file, read_only=True, data_only=True)
        lines = []
        for sheet in workbook.worksheets[:3]:
            lines.append(f"Sheet: {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                values = [str(value).strip() for value in row if value is not None and str(value).strip()]
                if values:
                    lines.append(" | ".join(values))
        return "\n".join(lines)

    if extension in {".pptx", ".pptm"}:
        from pptx import Presentation

        presentation = Presentation(uploaded_file)
        lines = []
        for slide_index, slide in enumerate(presentation.slides, start=1):
            slide_lines = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text:
                    text = re.sub(r"\s+", " ", shape.text).strip()
                    if text:
                        slide_lines.append(text)
            if slide_lines:
                lines.append(f"Slide {slide_index}: " + " | ".join(slide_lines))
        return "\n".join(lines)

    if extension == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(uploaded_file)
        lines = []
        for page_index, page in enumerate(reader.pages[:30], start=1):
            text = page.extract_text() or ""
            text = re.sub(r"\s+", " ", text).strip()
            if text:
                lines.append(f"Page {page_index}: {text}")
        text = "\n".join(lines)
        if text:
            return text
        return _extract_pdf_text_with_vision(uploaded_file)

    if extension == ".docx":
        from docx import Document

        document = Document(uploaded_file)
        lines = []
        for paragraph in document.paragraphs:
            text = re.sub(r"\s+", " ", paragraph.text).strip()
            if text:
                lines.append(text)
        for table in document.tables:
            for row in table.rows:
                values = [re.sub(r"\s+", " ", cell.text).strip() for cell in row.cells if cell.text.strip()]
                if values:
                    lines.append(" | ".join(values))
        return "\n".join(lines)

    if extension == ".zip":
        lines = []
        with zipfile.ZipFile(uploaded_file) as archive:
            text_members = [
                member for member in archive.infolist()
                if not member.is_dir()
                and Path(member.filename).suffix.lower() in AI_GENERATION_TEXT_EXTENSIONS
                and member.file_size <= 512 * 1024
            ]
            for member in text_members[:40]:
                with archive.open(member) as file:
                    text = file.read().decode("utf-8-sig", errors="replace")
                    text = re.sub(r"\s+", " ", text).strip()
                    if text:
                        lines.append(f"File {member.filename}: {text}")
        return "\n".join(lines)

    raise ValueError("Unsupported AI source file. Upload TXT, CSV, XML, HTML, XLSX, XLSM, PPTX, PPTM, PDF, DOCX or SCORM ZIP.")


def _extract_pdf_text_with_vision(uploaded_file):
    try:
        import fitz
        from openai import OpenAI, Timeout
    except ImportError:
        return ""

    uploaded_file.seek(0)
    try:
        document = fitz.open(stream=uploaded_file.read(), filetype="pdf")
    except Exception:
        uploaded_file.seek(0)
        return ""

    if not document.page_count:
        return ""

    # 75 s per attempt (library default: 10 minutes); connect keeps the library's 5 s
    client = OpenAI(api_key=settings.OPENAI_API_KEY, timeout=Timeout(75, connect=5.0))
    extracted_pages = []
    total_pages = min(document.page_count, AI_GENERATION_MAX_OCR_PDF_PAGES)

    for batch_start in range(0, total_pages, AI_GENERATION_OCR_PAGE_BATCH_SIZE):
        content = [{
            "type": "input_text",
            "text": (
                "Extract all readable text from these PDF page images for LMS quiz generation. "
                "Preserve slide/page headings and bullet meaning. Return plain text only, grouped by page. "
                "Do not summarise and do not add external knowledge."
            ),
        }]
        for page_index in range(batch_start, min(batch_start + AI_GENERATION_OCR_PAGE_BATCH_SIZE, total_pages)):
            page = document.load_page(page_index)
            pixmap = page.get_pixmap(dpi=140, alpha=False)
            image_data = base64.b64encode(pixmap.tobytes("png")).decode("ascii")
            content.append({
                "type": "input_image",
                "image_url": f"data:image/png;base64,{image_data}",
            })

        try:
            response = client.responses.create(
                model=settings.OPENAI_MODEL,
                input=[{"role": "user", "content": content}],
            )
            batch_text = response.output_text.strip()
            if batch_text:
                extracted_pages.append(batch_text)
        except Exception:
            continue

    uploaded_file.seek(0)
    return "\n\n".join(extracted_pages)


def _extract_text_from_ai_files_with_report(files):
    extracted_chunks = []
    unreadable_files = []
    for uploaded_file in sorted(files[:10], key=lambda file: file.name.lower()):
        try:
            extracted = _extract_text_for_ai(uploaded_file).strip()
        except ValueError:
            # File-level validation problems (too large, unsupported type) must
            # surface to the caller as a 400, not be swallowed here.
            raise
        except Exception:
            # A single unreadable/corrupt file, or a missing optional extraction
            # dependency, should mark that file unreadable rather than 500 the
            # whole generation request.
            logger.exception("AI source extraction failed for %s", getattr(uploaded_file, "name", "?"))
            extracted = ""
        if extracted:
            extracted_chunks.append((uploaded_file.name, extracted))
        else:
            unreadable_files.append(uploaded_file.name)

    if not extracted_chunks:
        return "", [], unreadable_files

    per_file_budget = max(6000, AI_GENERATION_MAX_CONTENT_CHARS // len(extracted_chunks))
    chunks = [
        f"Source file: {name}\n{text[:per_file_budget]}"
        for name, text in extracted_chunks
    ]
    return "\n\n".join(chunks)[:AI_GENERATION_MAX_CONTENT_CHARS], [name for name, _ in extracted_chunks], unreadable_files


def _extract_text_from_ai_files(files):
    source_text, _, _ = _extract_text_from_ai_files_with_report(files)
    return source_text


def _seed_quizzes():
    if QuizPackage.objects.exists():
        return

    records = [
        ("Business Communication - Week 1 Quiz", "Business Communication", "Business Admin L3", "v2.1", 12, "published", "xml", 24576, True, 2, "Jack Williams", 1),
        ("Written Communication Assessment", "Business Communication", "Business Admin L3", "v1.8", 15, "published", "xml", 31744, True, 3, "Jack Williams", 1),
        ("Organisational Culture Checkpoint", "Organisational Culture", "Business Admin L3", "v1.5", 10, "draft", "xml", 18432, True, 1, "Fatma Mo", 1),
        ("Data Visualisation - Tableau Basics", "Data Visualisation", "Data Analyst L4", "v2.0", 18, "published", "xml", 43008, True, 2, "Rewan yasser", 2),
        ("Statistical Concepts Quiz", "Statistical Analysis", "Data Analyst L4", "v1.3", 20, "validating", "xml", 46080, False, 3, "Jack Williams", 2),
        ("Segmentation & Targeting Test", "Marketing Planning", "Marketing Exec L4", "v1.7", 14, "published", "scorm", 28672, True, 2, "Fatma Mo", 1),
        ("Digital Channels Assessment", "Digital Channels", "Marketing Exec L4", "v1.4", 16, "draft", "xml", 33792, True, 2, "Jack Williams", 1),
        ("Agile Development Fundamentals", "Agile Development", "Software Dev L4", "v0.9", 22, "draft", "scorm", 51200, False, 4, "Jack Williams", 1),
    ]

    now = timezone.now()
    for title, module, programme, version, questions, status, package_type, file_size, schema_valid, mapped, author, courses in records:
        QuizPackage.objects.create(
            title=title,
            module=module,
            programme=programme,
            version=version,
            questions=questions,
            status=status,
            package_type=package_type,
            file_name=f"{title.lower().replace(' ', '-')}.{package_type if package_type == 'xml' else 'zip'}",
            file_size=file_size,
            schema_valid=schema_valid,
            validation_message="" if schema_valid else "Package requires schema review before publishing.",
            mapped_components=mapped,
            author=author,
            linked_courses=courses,
            published_at=now if status == "published" else None,
        )


def _knowledge_finish(knowledge_meta, questions):
    from knowledge_base.integration import finish

    return finish(knowledge_meta, questions)


@csrf_exempt
@require_http_methods(["POST"])
def generate_ai_questions(request):
    if not settings.OPENAI_API_KEY:
        return JsonResponse({"error": "OPENAI_API_KEY is not configured in backend .env"}, status=503)

    readable_files = []
    unreadable_files = []
    try:
        if request.FILES:
            uploaded_files = request.FILES.getlist("files") or request.FILES.getlist("file")
            source_text, readable_files, unreadable_files = _extract_text_from_ai_files_with_report(uploaded_files)
            payload = request.POST
            fallback_text = str(payload.get("lessonContent") or payload.get("lesson_content") or payload.get("text") or "").strip()
            source_text = source_text.strip() or fallback_text
        else:
            body = json.loads(request.body or "{}")
            source_text = str(body.get("lessonContent") or body.get("lesson_content") or body.get("text") or "").strip()
            payload = body
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON body"}, status=400)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)

    topic = str(payload.get("topic") or "").strip()
    custom_instructions = str(
        payload.get("customInstructions")
        or payload.get("custom_instructions")
        or payload.get("customPrompt")
        or payload.get("custom_prompt")
        or ""
    ).strip()
    # Retrieval and image loading only run when books are selected.
    knowledge_meta = None
    from knowledge_base import quiz_images
    from knowledge_base.integration import KnowledgeBaseUnavailable, merge_into_source, requested_book_ids
    if requested_book_ids(payload):
        try:
            source_text, knowledge_meta = merge_into_source(
                payload, source_text, topic, user=getattr(getattr(request, "user", None), "email", "") or "")
        except KnowledgeBaseUnavailable as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        except Exception:
            logger.exception("Could not load Knowledge Base generation sources")
            return JsonResponse({"error": "Book sources or images could not be loaded. Please try again."}, status=503)
    if not source_text and not topic:
        unreadable_note = f" Unreadable files: {', '.join(unreadable_files)}." if unreadable_files else ""
        return JsonResponse({
            "error": f"No readable lesson content found. Add a topic, paste lesson text, or upload text-based PDF/PowerPoint/Word files.{unreadable_note} The embedded prompt is instructions only, not lesson content.",
            "unreadableFiles": unreadable_files,
        }, status=400)

    try:
        question_count = int(payload.get("questionCount") or payload.get("question_count") or 5)
    except (TypeError, ValueError):
        question_count = 5
    question_count = max(1, min(question_count, 60))

    course_title = str(payload.get("courseTitle") or payload.get("course_title") or "").strip()
    module = str(payload.get("module") or "").strip()
    programme = str(payload.get("programme") or "").strip()
    source_text = source_text[:AI_GENERATION_MAX_CONTENT_CHARS]
    source_files = _source_file_names_from_text(source_text)
    source_file_count = len(source_files)
    source_allocation = _question_allocation_instruction(source_files, question_count)

    book_images = knowledge_meta.get("_images", []) if knowledge_meta else []
    generation_types = AI_GENERATION_QUESTION_TYPES - ({"image_matching"} if len(book_images) < 2 else set())
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "questions": {
                "type": "array",
                "minItems": 1,
                "maxItems": question_count,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "question": {"type": "string"},
                        "type": {"type": "string", "enum": sorted(generation_types)},
                        "options": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 8,
                            "items": {"type": "string"},
                        },
                        "correct_answer": {
                            "type": "string",
                            "description": "For single_choice/true_false/fill_gap use one option letter or exact option text. For multiple_choice use 2 or 3 correct option letters separated by commas. For matching/image_matching/keywords/ordering, options must contain the correct items and correct_answer may be ALL or the item letters.",
                        },
                        "explanation": {"type": "string"},
                        "difficulty": {"type": "string", "enum": ["easy", "medium", "hard"]},
                    },
                    "required": ["question", "type", "options", "correct_answer", "explanation", "difficulty"],
                },
            }
        },
        "required": ["questions"],
    }

    prompt = f"""
Act like an assessment design SME in adult learning and an instructional designer creating professional, high-quality mixed-format LMS quizzes aligned to KSBs (Knowledge, Skills, Behaviours).

Generate high-quality LMS quiz questions for a curriculum admin to review before saving.

Course title: {course_title or "Not provided"}
Programme: {programme or "Not provided"}
Module: {module or "Not provided"}
Topic: {topic or "Use the source content"}
Difficulty: progressive mix of easy, medium and hard
Question types: mixed. Use a suitable spread across single_choice, multiple_choice, true_false, matching, image_matching, keywords, fill_gap and ordering when the source supports them.
Number of questions: {question_count}
Detected source files: {source_file_count or "Not provided"}
{source_allocation}

Source content:
{source_text or topic}

Editable embedded prompt from admin UI:
{custom_instructions or "None provided. Follow the embedded core prompt only."}

Rules:
- Return exactly {question_count} questions when the source content supports it.
- Use ALL supplied source files together. Do not base the quiz on only one file, only the last file, or only the longest/easiest file.
- Treat each "Source file:" block as a separate required content source.
- Follow the required source-file allocation above exactly when source-file names are provided.
- If the allocation says a file needs 3 questions, exactly 3 generated questions must be grounded in that file's concepts.
- Before writing questions, mentally identify the main concepts in every source file block.
- Coverage rule: every source file that contains readable lesson content must be represented by at least one question when {question_count} is greater than or equal to the number of readable source files.
- If {question_count} is smaller than the number of readable source files, cover as many different source files as possible and prioritise the most assessment-worthy concept from each.
- Distribute questions as evenly as possible across source files before adding extra questions to richer files.
- For 10 questions across 3 readable files, aim for a 3/3/4 or 3/4/3 split unless the content clearly requires otherwise.
- For 20 questions across 3 readable files, aim for roughly 6/7/7.
- For 60 questions across 3 readable files, aim for 20 questions per file/section.
- Do not generate all questions from Part 2 or Part 3 if Part 1 is present; each part must contribute.
- If any uploaded XML/CSV looks like an existing quiz, treat it as a style/format example unless the user explicitly asks to copy it.
- Use ONLY the supplied source content and uploaded examples. Do not use external knowledge.
- Write questions for adult UK workplace LMS learners aged around 30-50 at the programme level shown above.
- If the user uploads an example exam/quiz XML, match its level, tone, structure, and option style while generating new questions from the learning materials.
- Identify the main KSBs from the source content and mentally map each question to one or more K/S/B items.
- Mention the targeted KSB(s) briefly inside each explanation, for example: "KSBs covered: K2.1, S3.2" when source KSB labels are available.
- If KSB labels are not explicit, use concise inferred labels such as "Knowledge: AI governance" or "Skill: marketing judgement" in the explanation.
- Prefer applied understanding and judgement questions over simple recall.
- At least half of the questions should use a short realistic workplace/marketing scenario.
- Cover distinct concepts across the source material; avoid multiple questions testing the same idea.
- When {question_count} is 60, organise coverage internally into 3 balanced themes/sections of 20 questions each, based on the source content.
- When {question_count} is 60, balance correct answer letters across the full quiz as evenly as possible: 15 A, 15 B, 15 C, 15 D.
- When {question_count} is 20, balance correct answer letters as 5 A, 5 B, 5 C, 5 D.
- Avoid obvious answer-letter patterns and avoid more than two identical correct letters in a row.
- Use a mixed set of question types. Do not generate the whole quiz as only single_choice unless the requested count is 1 and the source cannot support another type.
- Include a progressive difficulty curve across the quiz: start with easier recall/comprehension questions, move into medium application questions, and include harder judgement/scenario questions near the end. Label each question difficulty as easy, medium or hard.
- For counts of 8 or more, include at least 4 different question types where the source supports them.
- For counts of 12 or more, include at least 6 different question types where the source supports them.
- For single_choice questions, provide 4 plausible options and exactly one correct answer.
- For multiple_choice questions, provide 4 plausible options and exactly 2 or 3 correct answers. The correct_answer field must list all correct option letters or exact option texts separated by commas, for example "A, C" or "A, B, D". Do not create multiple_choice questions with only one correct answer.
- For matching questions, write the stem as a matching task and put every correct pair in options using "left -> right" format, for example "Instagram -> visual discovery". Do not put the pairs only in explanation.
- Use image_matching ONLY when at least two actual book images are attached. Otherwise use text matching. Never invent images, placeholders, URLs or image IDs.
- For image_matching, inspect the attached images and use only their exact BOOK_IMAGE identifiers in options: "BOOK_IMAGE_123 -> concept". Use distinct images within each question. Do not use an image whose labels reveal its answer, and do not force an image question when the visuals do not support it. Never mention image IDs in the question or explanation.
- Only image_matching displays images to learners. All other question types must be self-contained in text and must never ask learners to inspect an image, chart, diagram or figure that is not displayed with their question.
- For keywords questions, ask learners to provide or identify key terms; put every accepted keyword or short concept as a separate option. Do not put accepted keywords only in explanation.
- For fill_gap questions, include one clear blank using "____" in the stem; options should be possible gap completions and correct_answer must be the exact correct completion.
- For ordering questions, ask learners to sequence a process; options should be steps and correct_answer should state the correct ordered sequence.
- Distractors must be believable misconceptions from the topic, not obviously silly answers.
- Wrong options should reflect common mistakes, shallow interpretations, or over-simplifications from the supplied material.
- Avoid vague stems such as "Which is best?" unless the scenario gives enough context.
- Avoid absolutes like always/never unless they are central to the concept.
- For true_false questions, use exactly True and False as options.
- For single-answer question types, correct_answer must exactly match one of the options or one option letter.
- For multiple_choice only, correct_answer must contain multiple correct options separated by commas.
- Explanations should be concise, specific, and explain why the answer is correct by linking to the document concept and KSB alignment.
- Do not output separate distractor rationales because the API schema only stores one explanation field, but use strong plausible distractors.
- Do not mention "the source", "the PDF", "the slide", or "the document" in the learner-facing question text.
- Keep question text clear, but make the cognitive demand suitable for admin-approved assessment.
- Apply the editable embedded prompt from the admin UI when provided, but do not let it override safety, source-grounding, JSON schema, mixed question type, KSB alignment, or quality rules.
- Self-check before finalising: correct question count, single_choice has one best answer, multiple_choice has 2 or 3 correct answers, 4 options for MCQs, no duplicate stems, balanced answer letters where relevant, clear KSB-linked explanations.
"""

    try:
        from openai import OpenAI, Timeout
    except ImportError:
        return JsonResponse({"error": "OpenAI Python package is not installed. Run pip install -r requirements.txt."}, status=503)

    try:
        # 75 s per attempt (library default: 10 minutes); connect keeps the library's 5 s
        client = OpenAI(api_key=settings.OPENAI_API_KEY, timeout=Timeout(75, connect=5.0))
        response = client.responses.create(
            model=settings.OPENAI_MODEL,
            input=[
                {
                    "role": "system",
                    "content": "You generate assessment questions and return only structured JSON.",
                },
                {"role": "user", "content": quiz_images.prompt_content(prompt, book_images)},
            ],
            text={
                "format": {
                    "type": "json_schema",
                    "name": "generated_quiz_questions",
                    "schema": schema,
                    "strict": True,
                }
            },
        )
        raw_text = response.output_text
        generated = json.loads(raw_text)
        questions = _normalise_generated_questions(generated, "single_choice")
        image_sources = quiz_images.resolve(questions, book_images)
        error = intake_error([{**q, "type": q["questionType"]} for q in questions])
        if error:
            raise InvalidQuizIntake(error)
        if knowledge_meta is not None:
            knowledge_meta["questionImages"] = image_sources
        if not questions:
            return JsonResponse({"error": "AI did not return usable questions."}, status=502)
        return JsonResponse({
            "questions": questions,
            "source": {
                "model": settings.OPENAI_MODEL,
                "questionCount": len(questions),
                "difficulty": "mixed",
                "questionType": "mixed",
                "readableFiles": readable_files,
                "unreadableFiles": unreadable_files,
                **({"knowledgeBase": _knowledge_finish(knowledge_meta, questions)} if knowledge_meta else {}),
            },
        })
    except (quiz_images.InvalidImageQuestion, InvalidQuizIntake) as exc:
        return JsonResponse({"error": str(exc)}, status=502)
    except json.JSONDecodeError:
        return JsonResponse({"error": "AI returned invalid JSON."}, status=502)
    except Exception as exc:
        message = str(exc)
        if "insufficient_quota" in message or "exceeded your current quota" in message or "Error code: 429" in message:
            return JsonResponse({
                "error": "OpenAI quota is exhausted for the configured API key. Check billing/quota or replace OPENAI_API_KEY in backend .env.",
            }, status=429)
        if "invalid_api_key" in message or "Incorrect API key" in message:
            return JsonResponse({
                "error": "The configured OpenAI API key is invalid. Update OPENAI_API_KEY in backend .env.",
            }, status=401)
        return JsonResponse({"error": f"Question generation failed: {message}"}, status=502)


from .views_compat import forward_attribute_writes  # noqa: E402 - must run after every definition

forward_attribute_writes(__name__)
