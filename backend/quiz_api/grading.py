"""Database-free quiz grading shared by programme, free-course and preview adapters.

Preserves the existing scoring, duplicate-label and partial-credit rules.
Authorization, transactions, attempts and hours belong to each calling workflow.
"""
import json
import re

from .answer_keys import choice_label

IMAGE_MATCHING_KIND = "image_matching_pair"
IMAGE_SOURCE_PATTERN = re.compile(r"\.(png|jpe?g|gif|webp|svg)(?:[?#].*)?$", flags=re.IGNORECASE)


def _norm(text):
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _split_pair_text(value):
    parts = re.split(r"\s*(?:->|=>|=)\s*", str(value or ""), maxsplit=1)
    left = parts[0].strip() if parts else ""
    right = parts[1].strip() if len(parts) > 1 else ""
    return left, right


def _looks_like_image_source(value):
    text = str(value or "").strip()
    if not text:
        return False
    if text.startswith("data:image/"):
        return True
    return text.lower().startswith(("http://", "https://")) and bool(IMAGE_SOURCE_PATTERN.search(text))


def _parse_image_matching_answer(value):
    text = str(value or "").strip()
    if text.startswith("{"):
        try:
            payload = json.loads(text)
        except (TypeError, ValueError):
            payload = None
        if isinstance(payload, dict):
            image_url = str(payload.get("imageUrl") or "").strip()
            label = str(payload.get("label") or payload.get("left") or "").strip()
            match = str(payload.get("match") or payload.get("right") or "").strip()
            kind = str(payload.get("kind") or "").strip()
            if (image_url or label or match) and (not kind or kind == IMAGE_MATCHING_KIND):
                return {
                    "left": label,
                    "right": match,
                    "imageUrl": image_url,
                }

    left, right = _split_pair_text(text)
    image_url = left if _looks_like_image_source(left) else ""
    return {
        "left": "" if image_url else left,
        "right": right,
        "imageUrl": image_url,
    }


def _pair_display_label(parsed_pair, index):
    label = str(parsed_pair.get("left") or "").strip()
    if parsed_pair.get("imageUrl"):
        return label or f"Image {chr(65 + index)}"
    return label or f"Item {index + 1}"


def _answer_text_by_id(answers):
    return {a["id"]: a["text"] for a in answers}


def _grade_question(question, submitted):
    """Return a dict describing how one question was graded: points earned/
    possible, whether it was fully correct, and human-readable text for what
    the learner chose vs. what the correct answer actually was (so a stored
    attempt can show "you answered X, the correct answer was Y" without a
    second lookup against curriculum.quiz_answers)."""
    points = question["points"] or 1
    qtype = question["type"]
    answers = question["answers"]
    by_id = _answer_text_by_id(answers)

    if qtype in ("single_choice", "true_false"):
        correct_ids = {a["id"] for a in answers if a["isCorrect"]}
        chosen_id = _coerce_id(submitted) if isinstance(submitted, (int, str)) else None
        correct_labels = {choice_label(by_id[i]) for i in correct_ids}
        ok = chosen_id in by_id and choice_label(by_id[chosen_id]) in correct_labels
        return {
            "earned": points if ok else 0, "possible": points, "correct": ok,
            "chosenAnswer": by_id.get(chosen_id) if chosen_id is not None else None,
            "correctAnswer": ", ".join(dict.fromkeys(by_id[i] for i in sorted(correct_ids))),
            # ID form (for the slim stored record); resolved back to text on display.
            "chosenAnswerId": chosen_id,
            "correctAnswerId": sorted(correct_ids),
        }

    if qtype == "multiple_choice":
        correct_ids = {a["id"] for a in answers if a["isCorrect"]}
        submitted_ids = {_coerce_id(v) for v in submitted} if isinstance(submitted, list) else set()
        chosen_labels = {choice_label(by_id[i]) for i in submitted_ids if i in by_id}
        correct_labels = {choice_label(by_id[i]) for i in correct_ids}
        ok = submitted_ids.issubset(by_id) and chosen_labels == correct_labels and bool(correct_labels)
        return {
            "earned": points if ok else 0, "possible": points, "correct": ok,
            "chosenAnswer": ", ".join(dict.fromkeys(by_id[i] for i in by_id if i in submitted_ids)) or None,
            "correctAnswer": ", ".join(dict.fromkeys(by_id[i] for i in by_id if i in correct_ids)),
            "chosenAnswerId": sorted(submitted_ids),
            "correctAnswerId": sorted(correct_ids),
        }

    if qtype == "fill_gap":
        accepted = {_norm(a["text"]) for a in answers}
        ok = isinstance(submitted, str) and _norm(submitted) in accepted
        return {
            "earned": points if ok else 0, "possible": points, "correct": ok,
            "chosenAnswer": submitted if isinstance(submitted, str) and submitted else None,
            "correctAnswer": " / ".join(a["text"] for a in answers),
        }

    if qtype in ("matching", "image_matching"):
        pairs = []
        for index, a in enumerate(answers):
            if qtype == "image_matching":
                parsed = _parse_image_matching_answer(a["text"])
                legacy_key = parsed["left"] or parsed["imageUrl"]
            else:
                left, right = _split_pair_text(a["text"])
                parsed = {"left": left, "right": right, "imageUrl": ""}
                legacy_key = left

            pairs.append({
                "id": a["id"],
                "displayLeft": _pair_display_label(parsed, index),
                "legacyKey": str(legacy_key or "").strip(),
                "right": parsed["right"],
            })

        submitted_map = submitted if isinstance(submitted, dict) else {}

        def submitted_value(pair):
            for key in (str(pair["id"]), pair["legacyKey"], pair["displayLeft"]):
                if key and key in submitted_map:
                    return submitted_map.get(key) or ""
            return ""

        total = len(pairs) or 1
        matched = sum(1 for pair in pairs if _norm(submitted_value(pair)) == _norm(pair["right"]))
        ok = matched == total
        earned = round(points * matched / total, 2)
        chosen_pairs = "; ".join(f"{pair['displayLeft']} -> {submitted_value(pair) or '(no answer)'}" for pair in pairs)
        correct_pairs = "; ".join(f"{pair['displayLeft']} -> {pair['right']}" for pair in pairs)
        return {
            "earned": earned, "possible": points, "correct": ok,
            "chosenAnswer": chosen_pairs or None, "correctAnswer": correct_pairs,
        }

    if qtype == "ordering":
        correct_order = [a["id"] for a in sorted(answers, key=lambda a: a["sortOrder"])]
        submitted_order = [_coerce_id(v) for v in submitted] if isinstance(submitted, list) else []
        ok = (
            len(submitted_order) == len(correct_order)
            and len(set(submitted_order)) == len(correct_order)
            and all(i in by_id for i in submitted_order)
            and [choice_label(by_id[i]) for i in submitted_order] == [choice_label(by_id[i]) for i in correct_order]
        )
        return {
            "earned": points if ok else 0, "possible": points, "correct": ok,
            "chosenAnswer": " -> ".join(by_id[i] for i in submitted_order if i in by_id) or None,
            "correctAnswer": " -> ".join(by_id[i] for i in correct_order),
            "chosenAnswerId": submitted_order,
            "correctAnswerId": correct_order,
        }

    if qtype == "keywords":
        accepted = {_norm(a["text"]) for a in answers}
        submitted_words = [str(v) for v in submitted] if isinstance(submitted, list) else []
        submitted_norm = {_norm(v) for v in submitted_words}
        total = len(accepted) or 1
        matched = len(accepted & submitted_norm)
        ok = matched == total
        earned = round(points * matched / total, 2)
        return {
            "earned": earned, "possible": points, "correct": ok,
            "chosenAnswer": ", ".join(w for w in submitted_words if w.strip()) or None,
            "correctAnswer": ", ".join(a["text"] for a in answers),
        }

    return {"earned": 0, "possible": points, "correct": False, "chosenAnswer": None, "correctAnswer": None}


def _coerce_id(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


