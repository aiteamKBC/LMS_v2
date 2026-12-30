"""Validate uploaded quiz packages (XML, SCORM, Excel, CSV) and pull their questions.

Moved from quiz_api/views.py unchanged.
"""
import csv
import io
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from quiz_api.intake import InvalidQuizIntake
from quiz_api.question_import.domain.question_parsing import (
    _extract_csv_questions,
    _extract_json_object_from_javascript,
    _parse_questions_from_course_data,
    _parse_questions_from_text,
    _parse_questions_from_xml,
)


def _extract_excel_questions(uploaded_file):
    from openpyxl import load_workbook

    uploaded_file.seek(0)
    workbook = load_workbook(uploaded_file, read_only=True, data_only=True)
    try:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerows(workbook.active.iter_rows(values_only=True))
        return _extract_csv_questions(io.BytesIO(output.getvalue().encode("utf-8")))
    finally:
        workbook.close()
        uploaded_file.seek(0)


def _validate_xml(uploaded_file):
    uploaded_file.seek(0)
    try:
        tree = ElementTree.parse(uploaded_file)
        root = tree.getroot()
        parsed_questions = _parse_questions_from_xml(root)
        questions = len(parsed_questions) or len(root.findall(".//question"))
        title_node = root.find(".//title")
        record_node = root.find(".//record")
        title = title_node.text.strip() if title_node is not None and title_node.text else ""
        if not title and record_node is not None:
            title = record_node.findtext("Quiz_Title") or ""
        metadata = {}
        if record_node is not None:
            metadata = {
                "programme": record_node.findtext("Course_Name") or "",
                "module": record_node.findtext("Section_Name") or "",
            }
        return True, "", questions, title.strip(), parsed_questions, metadata
    except (ElementTree.ParseError, InvalidQuizIntake) as exc:
        return False, f"XML validation error: {exc}", 0, "", [], {}
    finally:
        uploaded_file.seek(0)


def _validate_scorm(uploaded_file):
    uploaded_file.seek(0)
    try:
        with zipfile.ZipFile(uploaded_file) as package:
            names = package.namelist()
            has_manifest = any(Path(name).name.lower() == "imsmanifest.xml" for name in names)
            message = "" if has_manifest else "SCORM package is missing imsmanifest.xml"
            parsed_questions = []
            detected_title = ""
            metadata = {}

            for name in names:
                lower_name = name.lower()
                if lower_name.endswith("/") or lower_name.endswith((".png", ".jpg", ".jpeg", ".gif", ".css")):
                    continue

                try:
                    raw = package.read(name)
                    text = raw.decode("utf-8-sig", errors="replace")
                except Exception:
                    continue

                if lower_name.endswith(".xml") and Path(name).name.lower() != "imsmanifest.xml":
                    try:
                        root = ElementTree.fromstring(text)
                    except ElementTree.ParseError:
                        root = None
                    if root is not None:
                        parsed_questions = _parse_questions_from_xml(root)
                        if parsed_questions:
                            title_node = root.find(".//title")
                            detected_title = title_node.text.strip() if title_node is not None and title_node.text else detected_title
                            break

                if lower_name.endswith((".js", ".json")):
                    try:
                        data = json.loads(text) if lower_name.endswith(".json") else _extract_json_object_from_javascript(text)
                    except json.JSONDecodeError:
                        data = None
                    if isinstance(data, dict):
                        questions = _parse_questions_from_course_data(data)
                        if questions:
                            parsed_questions = questions
                            detected_title = data.get("quizTitle") or data.get("title") or detected_title
                            metadata = {
                                "programme": data.get("courseName") or "",
                                "module": data.get("sectionName") or "",
                            }
                            break

                if lower_name.endswith(".txt") and not parsed_questions:
                    parsed_questions = _parse_questions_from_text(text)
                    if parsed_questions:
                        break

            question_count = len(parsed_questions)
            if has_manifest and not parsed_questions:
                message = "SCORM package uploaded, but no readable quiz questions were found inside it."
            return has_manifest, message, question_count, str(detected_title).strip(), parsed_questions, metadata
    except zipfile.BadZipFile:
        return False, "SCORM upload must be a valid .zip package", 0, "", [], {}
    finally:
        uploaded_file.seek(0)


def _extract_questions_from_upload(uploaded_file, package_type):
    try:
        if package_type == "excel":
            questions, detected_title, metadata = _extract_excel_questions(uploaded_file)
        elif package_type == "csv":
            questions, detected_title, metadata = _extract_csv_questions(uploaded_file)
        else:
            return True, "", 0, "", [], {}
    except Exception as exc:
        uploaded_file.seek(0)
        return False, f"Could not read questions from file: {exc}", 0, "", [], {}

    uploaded_file.seek(0)
    return True, "", len(questions), detected_title, questions, metadata
