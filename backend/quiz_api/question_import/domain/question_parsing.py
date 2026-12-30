"""Reading quiz questions out of uploaded text, XML, course data and CSV; no I/O.

Moved from quiz_api/views.py unchanged. views re-exports every name.
"""
import csv
import html
import io
import json
import re

from quiz_api.intake import InvalidQuizIntake, key_indexes
from quiz_api.question_types import normalise_question_type as _normalise_question_type


def _package_type_from_extension(extension):
    mapping = {
        ".xml": "xml",
        ".zip": "scorm",
        ".scorm": "scorm",
        ".xlsx": "excel",
        ".xlsm": "excel",
        ".csv": "csv",
    }
    return mapping.get(extension, "file")


def _normalise_correct_answer(value):
    if value is None:
        return ""
    text = str(value).strip()
    match = re.fullmatch(r"([A-Z])(?:\s*[\).:\-\u2013\u2014]\s*.*)?", text, flags=re.IGNORECASE)
    return match.group(1).upper() if match else text.lower()


def _correct_answer_index(value):
    key = _normalise_correct_answer(value)
    if key.isdigit():
        return max(int(key) - 1, 0)
    if len(key) == 1 and key.isalpha():
        return ord(key.upper()) - ord("A")
    return 0


def _question_from_parts(text, options, correct_answer="", explanation="", question_type="single_choice"):
    question_type = _normalise_question_type(question_type or "single_choice")
    answers = []
    option_positions = []
    for index, raw_option in enumerate(options):
        option = str(raw_option or "").strip()
        if not option:
            continue
        letter = chr(65 + index)
        # Only remove an explicit marker for this option's position. Natural
        # text such as 'A private memo' and 'X (Twitter)' is not a marker.
        option = re.sub(rf"^{letter}[\).:]\s+", "", option, flags=re.IGNORECASE).strip()
        answers.append({
            "text": option,
            "is_correct": False,
            "sort_order": index,
        })
        option_positions.append(index)

    key_text = str(correct_answer or "").strip()
    # Preserve original positions when blank CSV columns precede a keyed option.
    padded = [""] * len(options)
    for index, answer in enumerate(answers):
        padded[option_positions[index]] = answer["text"]
    selected = key_indexes(padded, key_text, ordered=question_type == "ordering", multiple=question_type == "multiple_choice")
    if question_type == "ordering":
        answers = [dict(text=padded[position], is_correct=True, sort_order=index)
                   for index, position in enumerate(selected)]
    elif question_type == "fill_gap":
        answers = [dict(text=answer["text"], is_correct=True, sort_order=index)
                   for index, answer in enumerate(a for a in answers if a["sort_order"] in selected)]
    else:
        for answer in answers:
            answer["is_correct"] = question_type in {"matching", "image_matching", "keywords"} or answer["sort_order"] in selected

    return {
        "text": text.strip(),
        "question_type": question_type,
        "answers": answers,
        "explanation": explanation.strip(),
    }


def _parse_questions_from_text(text):
    questions = []
    current_text = ""
    current_options = []
    current_answer = ""
    current_explanation = ""

    def flush():
        nonlocal current_text, current_options, current_answer, current_explanation
        if current_text:
            questions.append(_question_from_parts(current_text, current_options, current_answer, current_explanation))
        current_text = ""
        current_options = []
        current_answer = ""
        current_explanation = ""

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        question_match = re.match(r"^(?:Q(?:uestion)?\s*)?\d+[\).:-]\s*(.+)$", line, flags=re.IGNORECASE)
        if question_match:
            flush()
            current_text = question_match.group(1).strip()
            continue

        q_prefix = re.match(r"^Q(?:uestion)?[\s:.-]+(.+)$", line, flags=re.IGNORECASE)
        if q_prefix:
            flush()
            current_text = q_prefix.group(1).strip()
            continue

        option_match = re.match(r"^([A-H])[\).:-]\s*(.+)$", line, flags=re.IGNORECASE)
        if option_match:
            current_options.append(f"{option_match.group(1).upper()}. {option_match.group(2).strip()}")
            continue

        answer_match = re.match(r"^(?:answer|correct\s*answer|correct)[:\s-]+(.+)$", line, flags=re.IGNORECASE)
        if answer_match:
            current_answer = answer_match.group(1).strip()
            continue

        explanation_match = re.match(r"^(?:explanation|feedback)[:\s-]+(.+)$", line, flags=re.IGNORECASE)
        if explanation_match:
            current_explanation = explanation_match.group(1).strip()
            continue

        if current_options:
            current_options[-1] = f"{current_options[-1]} {line}"
        elif current_text:
            current_text = f"{current_text} {line}"

    flush()
    return [question for question in questions if question["text"]]


def _parse_questions_from_xml(root):
    def local_tag(node):
        return str(node.tag or "").rsplit("}", 1)[-1].lower()

    def descendants(node, *tags):
        wanted = {str(tag).lower() for tag in tags}
        return [child for child in node.iter() if child is not node and local_tag(child) in wanted]

    def direct_child_text(node, *tags):
        wanted = {str(tag).lower() for tag in tags}
        for child in list(node):
            if local_tag(child) in wanted:
                value = "".join(child.itertext()).strip()
                if value:
                    return value
        return ""

    def nested_values(node, container_tags, value_tags):
        containers = descendants(node, *container_tags)
        values = []
        for container in containers:
            for child in descendants(container, *value_tags):
                value = "".join(child.itertext()).strip()
                if value:
                    values.append((child, value))
        return values

    def marked_correct(node):
        value = str(node.get("correct") or "").strip().lower()
        if value in {"true", "1", "yes"}:
            return True
        try:
            return float(node.get("fraction") or 0) > 0
        except (TypeError, ValueError):
            return False

    def answer_letters(indexes):
        return ", ".join(chr(65 + index) for index in indexes)

    parsed = []
    record_nodes = root.findall(".//record")
    if record_nodes:
        for record_node in record_nodes:
            question_text = record_node.findtext("Question_Title") or record_node.findtext("question_title") or ""
            if not question_text:
                continue
            correct_answer = record_node.findtext("Answer") or record_node.findtext("answer") or ""
            explanation_index = _correct_answer_index(correct_answer)
            explanation_tag = "Question_Explanation" if explanation_index == 0 else f"Question_Explanation_{explanation_index}"
            options = [
                record_node.findtext("Option_1"),
                record_node.findtext("Option_2"),
                record_node.findtext("Option_3"),
                record_node.findtext("Option_4"),
                record_node.findtext("Option_5"),
            ]
            parsed.append(_question_from_parts(
                question_text,
                options,
                correct_answer,
                record_node.findtext(explanation_tag) or "",
                record_node.findtext("Question_Type") or "single_choice",
            ))
        return parsed

    for question_node in descendants(root, "question"):
        text = (
            question_node.findtext("stem")
            or question_node.findtext("text")
            or question_node.findtext("question_text")
            or question_node.get("text")
            or ""
        )
        question_type = _normalise_question_type(
            question_node.get("type")
            or direct_child_text(question_node, "question_type", "questionType")
            or "single_choice"
        )
        options = []
        correct_indexes = []

        if question_type in {"single_choice", "multiple_choice", "true_false"}:
            option_nodes = descendants(question_node, "option")
            if not option_nodes:
                option_nodes = [node for node, _value in nested_values(question_node, {"answers"}, {"answer"})]
            for option_node in option_nodes:
                option_text = "".join(option_node.itertext()).strip()
                if not option_text:
                    continue
                option_index = len(options)
                options.append(option_text)
                if marked_correct(option_node):
                    correct_indexes.append(option_index)
        elif question_type in {"matching", "image_matching"}:
            for pair_node in descendants(question_node, "pair"):
                left = direct_child_text(pair_node, "left")
                right = direct_child_text(pair_node, "right")
                image_url = direct_child_text(pair_node, "image", "image_url", "imageUrl")
                label = direct_child_text(pair_node, "display", "label") or left
                if not right or not (left or image_url or label):
                    raise InvalidQuizIntake("Matching pairs need both a prompt/image and an answer.")
                if question_type == "image_matching" and image_url:
                    options.append(json.dumps({
                        "kind": "image_matching_pair",
                        "imageUrl": image_url,
                        "label": label,
                        "match": right,
                    }, separators=(",", ":")))
                else:
                    options.append(f"{left or label} -> {right}")
            correct_indexes = list(range(len(options)))
        elif question_type == "keywords":
            options = [value for _node, value in nested_values(
                question_node,
                {"acceptedkeywords", "accepted_keywords", "keywords"},
                {"keyword"},
            )]
            correct_indexes = list(range(len(options)))
        elif question_type == "fill_gap":
            options = [value for _node, value in nested_values(
                question_node,
                {"acceptedanswers", "accepted_answers"},
                {"answer"},
            )]
            if not options:
                option_nodes = descendants(question_node, "option")
                has_markers = any(node.get("correct") is not None or node.get("fraction") is not None for node in option_nodes)
                options = ["".join(node.itertext()).strip() for node in option_nodes
                           if "".join(node.itertext()).strip() and (not has_markers or marked_correct(node))]
            correct_indexes = list(range(len(options)))
        elif question_type == "ordering":
            item_nodes = descendants(question_node, "item")
            items = [
                (str(node.get("id") or index + 1).strip(), "".join(node.itertext()).strip())
                for index, node in enumerate(item_nodes)
                if "".join(node.itertext()).strip()
            ]
            correct_order = direct_child_text(question_node, "correctOrder", "correct_order")
            order_ids = [value.strip() for value in re.split(r"[,;|]", correct_order) if value.strip()]
            if order_ids:
                by_id = {item_id: value for item_id, value in items}
                if len(by_id) != len(items) or len(order_ids) != len(items) or set(order_ids) != set(by_id):
                    raise InvalidQuizIntake("The correct order must contain every item exactly once.")
                options = [by_id[item_id] for item_id in order_ids]
            else:
                options = [value for _item_id, value in items]
            correct_indexes = list(range(len(options)))
        else:
            option_nodes = descendants(question_node, "option")
            for option_node in option_nodes:
                option_text = "".join(option_node.itertext()).strip()
                if not option_text:
                    continue
                option_index = len(options)
                options.append(option_text)
                if marked_correct(option_node):
                    correct_indexes.append(option_index)

        if text:
            question = _question_from_parts(
                text,
                options,
                answer_letters(correct_indexes),
                question_node.findtext("feedback") or "",
                question_type,
            )
            try:
                question["points"] = max(int(question_node.get("points") or 1), 1)
            except (TypeError, ValueError):
                question["points"] = 1
            parsed.append(question)
    return parsed


def _parse_questions_from_course_data(data):
    parsed = []
    questions = data.get("questions", []) if isinstance(data, dict) else []
    if not isinstance(questions, list):
        return parsed

    for question in questions:
        if not isinstance(question, dict):
            continue
        text = question.get("title") or question.get("text") or question.get("question") or ""
        options = question.get("options", [])
        option_texts = []
        correct_answer = question.get("answer") or question.get("correctAnswer") or question.get("correct_answer") or ""
        explanation = question.get("explanation") or question.get("feedback") or ""

        if isinstance(options, list):
            for index, option in enumerate(options):
                if isinstance(option, dict):
                    option_texts.append(option.get("text") or option.get("title") or option.get("label") or "")
                    option_id = str(option.get("id", "")).strip()
                    if not explanation and correct_answer and option_id == str(correct_answer).strip():
                        explanation = option.get("explanation") or ""
                    if not correct_answer and option.get("correct") is True:
                        correct_answer = option_id or str(index + 1)
                        explanation = option.get("explanation") or explanation
                else:
                    option_texts.append(str(option))

        if text:
            parsed.append(_question_from_parts(
                str(text),
                option_texts,
                correct_answer,
                str(explanation),
                _normalise_question_type(question.get("type") or question.get("questionType") or question.get("question_type")),
            ))
    return parsed


def _extract_json_object_from_javascript(text):
    object_start = text.find("{")
    if object_start == -1:
        return None
    decoder = json.JSONDecoder()
    try:
        data, _ = decoder.raw_decode(text[object_start:])
        return data
    except json.JSONDecodeError:
        return None


def _extract_csv_questions(uploaded_file):
    text = _decode_uploaded_text(uploaded_file)
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    for index, row in enumerate(rows, 2):
        if None in row and any(str(value or "").strip() for value in row[None]):
            raise InvalidQuizIntake(f"CSV row {index}: Too many columns. Quote text containing commas.")
    parsed = []
    detected_title = ""
    metadata = {}

    field_names = {str(field or "").strip().lower() for field in (reader.fieldnames or [])}
    grouped_answer_format = {"question_id", "question_text", "option_text", "is_correct"}.issubset(field_names)
    if grouped_answer_format:
        grouped = {}
        for row in rows:
            normalised = {key.strip().lower(): value for key, value in row.items() if key}
            question_id = str(normalised.get("question_id") or normalised.get("id") or "").strip()
            question_text = _clean_csv_text(normalised.get("question_text") or normalised.get("question") or "")
            option_text = _clean_csv_text(normalised.get("option_text") or normalised.get("answer_text") or "")
            if not question_id or not question_text or not option_text:
                if any(str(value or "").strip() for value in normalised.values()):
                    raise InvalidQuizIntake("Each grouped answer row needs question_id, question_text and option_text.")
                continue
            item = grouped.setdefault(question_id, {
                "text": question_text,
                "type": _normalise_question_type(normalised.get("question_type") or "single_choice"),
                "options": [],
                "correct_letters": [],
                "explanation": _clean_csv_text(normalised.get("explanation") or normalised.get("feedback") or ""),
                "title": str(normalised.get("quiz_title") or normalised.get("title") or "").strip(),
            })
            if item["text"] != question_text or item["type"] != _normalise_question_type(normalised.get("question_type") or "single_choice"):
                raise InvalidQuizIntake(f"Question {question_id}: Grouped rows disagree on question text or type.")
            answer_index = len(item["options"])
            item["options"].append(option_text)
            if _csv_truthy(normalised.get("is_correct")):
                item["correct_letters"].append(chr(65 + answer_index))
            if not item["explanation"]:
                item["explanation"] = _clean_csv_text(normalised.get("explanation") or normalised.get("feedback") or "")

        for item in grouped.values():
            detected_title = detected_title or item["title"]
            correct_answer = ", ".join(item["correct_letters"])
            if item["type"] == "keywords":
                accepted = [option for index, option in enumerate(item["options"])
                            if chr(65 + index) in item["correct_letters"]]
                parsed.append(_question_from_parts(item["text"], accepted, "", item["explanation"], item["type"]))
            else:
                parsed.append(_question_from_parts(item["text"], item["options"], correct_answer, item["explanation"], item["type"]))
        uploaded_file.seek(0)
        return parsed, detected_title, metadata

    for row in rows:
        normalised = {key.strip().lower(): value for key, value in row.items() if key}

        def get(*names):
            for name in names:
                key = name.strip().lower()
                variants = {
                    key,
                    key.replace("_", " "),
                    key.replace(" ", "_"),
                    key.replace("-", "_"),
                }
                for variant in variants:
                    if variant in normalised and str(normalised[variant]).strip():
                        return normalised[variant]
            return ""

        question_text = _clean_csv_text(get("question title", "question", "question_text", "question text", "stem"))
        if not question_text:
            if any(get(key) for key in ("option_a", "option_b", "option_c", "option_d", "a", "b", "option 1", "correct_answer", "matching_pairs", "keywords", "ordering_items")):
                raise InvalidQuizIntake("A row with answers needs question text; no rows were imported.")
            continue
        detected_title = detected_title or str(get("quiz_title", "quiz title", "title")).strip()
        metadata.setdefault("programme", str(get("programme", "course_name", "course name")).strip())
        metadata.setdefault("module", str(get("module", "section_name", "section name", "part")).strip())
        question_type = _normalise_question_type(get("question_type", "question type") or "single_choice")
        options = [
            get("option 1", "option_1", "option_a", "option a", "a"),
            get("option 2", "option_2", "option_b", "option b", "b"),
            get("option 3", "option_3", "option_c", "option c", "c"),
            get("option 4", "option_4", "option_d", "option d", "d"),
            get("option 5", "option_5", "option_e", "option e"),
        ]
        correct_answer = get("correct_answer", "correct answer", "answer", "correct")
        if question_type in {"matching", "image_matching"}:
            pairs = get("matching_pairs", "matching pairs")
            if pairs:
                options = [item.strip().replace(" = ", " -> ") for item in re.split(r"\s*\|\s*", pairs) if item.strip()]
            correct_answer = correct_answer or ", ".join(chr(65 + index) for index in range(len(options)))
        elif question_type == "keywords":
            keywords = get("keywords")
            if keywords:
                options = [item.strip() for item in re.split(r"\s*[;|]\s*", keywords) if item.strip()]
            correct_answer = correct_answer or ", ".join(chr(65 + index) for index in range(len(options)))
        elif question_type == "ordering":
            ordering_items = get("ordering_items", "ordering items")
            if ordering_items:
                options = [item.strip() for item in re.split(r"\s*(?:>|;|\|)\s*", ordering_items) if item.strip()]
                correct_answer = correct_answer or ", ".join(chr(65 + index) for index in range(len(options)))
        elif question_type == "fill_gap" and not any(str(option or "").strip() for option in options) and correct_answer:
            options = [correct_answer]
        explanation_index = _correct_answer_index(correct_answer)
        explanation_key = "question explanation" if explanation_index == 0 else f"question explanation_{explanation_index}"
        explanation = _clean_csv_text(get(explanation_key, "question explanation", "explanation", "feedback"))
        parsed.append(_question_from_parts(question_text, options, correct_answer, explanation, question_type))
    uploaded_file.seek(0)
    return parsed, detected_title, metadata


def _decode_uploaded_text(uploaded_file):
    uploaded_file.seek(0)
    raw = uploaded_file.read()
    uploaded_file.seek(0)
    last_error = None
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError as exc:
            last_error = exc
    if last_error:
        raise last_error
    return raw.decode("utf-8-sig", errors="replace")


def _clean_csv_text(value):
    text = html.unescape(str(value or "").replace("\xa0", " "))
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"[ \t\r\f\v]+", " ", text).strip()


def _csv_truthy(value):
    flag = str(value or "").strip().lower()
    if flag not in {"yes", "true", "1", "y", "correct", "no", "false", "0", "n", "incorrect", ""}:
        raise InvalidQuizIntake("Use true/false or 1/0 for is_correct.")
    return flag in {"yes", "true", "1", "y", "correct"}
