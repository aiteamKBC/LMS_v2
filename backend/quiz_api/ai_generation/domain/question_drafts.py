"""Prompt allocation and clean-up of AI-drafted questions; no I/O.

The OpenAI calls stay in quiz_api/views.py (config/test_outbound_timeouts_no_db.py
pins them there). Moved from quiz_api/views.py unchanged.
"""
import re

from quiz_api.intake import InvalidQuizIntake
from quiz_api.question_import.domain.question_parsing import _question_from_parts
from quiz_api.question_types import normalise_question_type as _normalise_question_type


def _source_file_names_from_text(source_text):
    return [name.strip() for name in re.findall(r"^Source file:\s*(.+)$", source_text, flags=re.MULTILINE)]


def _question_allocation_instruction(source_files, question_count):
    if not source_files:
        return "No uploaded source-file split was detected; distribute questions across the distinct themes in the source content."

    readable_files = list(dict.fromkeys(source_files))
    if question_count < len(readable_files):
        selected = readable_files[:question_count]
        return (
            "Required source coverage: create one question from each of these files and do not repeat a file: "
            + "; ".join(selected)
            + "."
        )

    base_count = question_count // len(readable_files)
    remainder = question_count % len(readable_files)
    allocations = []
    for index, name in enumerate(readable_files):
        extra = 1 if index >= len(readable_files) - remainder and remainder else 0
        allocations.append((name, base_count + extra))

    return (
        "Required source-file allocation: "
        + "; ".join(f"{name} = exactly {count} questions" for name, count in allocations)
        + ". This allocation is mandatory; do not overrepresent one file."
    )


def _normalise_generated_questions(data, default_type="single_choice"):
    raw_questions = data.get("questions", []) if isinstance(data, dict) else []
    if not isinstance(raw_questions, list):
        raise InvalidQuizIntake("AI questions must be a list.")
    normalised = []
    for question_index, item in enumerate(raw_questions):
        if not isinstance(item, dict):
            raise InvalidQuizIntake(f"Question {question_index + 1}: Expected a question object.")
        text = str(item.get("question") or item.get("text") or "").strip()
        question_type = _normalise_question_type(item.get("type") or default_type)
        raw_options = item.get("options") if isinstance(item.get("options"), list) else []
        if any(not isinstance(option, str) for option in raw_options):
            raise InvalidQuizIntake(f"Question {question_index + 1}: Answer options must be text.")
        options = [option.strip() for option in raw_options]
        correct_answer = str(item.get("correct_answer") or item.get("correctAnswer") or "").strip()
        explanation = str(item.get("explanation") or item.get("feedback") or "").strip()

        if question_type in {"matching", "image_matching"} and not options:
            pair_source = correct_answer
            if "|" in pair_source:
                pair_source = pair_source.split("|", 1)[1]
            options = [part.strip() for part in re.split(r"\s*(?:;|\n)\s*", pair_source) if part.strip()]
        if question_type == "keywords" and not options:
            keyword_source = correct_answer
            if "|" in keyword_source:
                keyword_source = keyword_source.split("|", 1)[1]
            options = [part.strip() for part in re.split(r"\s*(?:,|;|\n|\|)\s*", keyword_source) if part.strip()]
        if question_type == "fill_gap" and not options and correct_answer:
            options = [correct_answer]
        parsed = _question_from_parts(text, options, correct_answer, question_type=question_type)
        if question_type in {"ordering", "fill_gap"}:
            options = [answer["text"] for answer in parsed["answers"]]
            correct_indexes = set(range(len(options)))
        else:
            correct_indexes = {answer["sort_order"] for answer in parsed["answers"] if answer["is_correct"]}

        answers = [
            {
                "id": -((question_index + 1) * 100 + answer_index + 1),
                "text": option,
                "isCorrect": answer_index in correct_indexes,
            }
            for answer_index, option in enumerate(options)
        ]
        normalised.append({
            "id": -(question_index + 1),
            "text": text,
            "questionType": question_type,
            "explanation": explanation,
            "answers": answers,
        })
    return normalised
