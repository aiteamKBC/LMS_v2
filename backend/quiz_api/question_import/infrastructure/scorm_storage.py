"""The stored SCORM package: whether it is readable, and its extracted copy for launch.

Moved from quiz_api/views.py unchanged; logs on the views channel as before.
"""
import logging
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from django.conf import settings
from django.http import Http404
from quiz_api.question_import.domain.scorm_paths import _normalise_scorm_zip_path

logger = logging.getLogger('quiz_api.views')


def _manifest_launch_path(package):
    names = package.namelist()
    available = {_normalise_scorm_zip_path(name).lower() for name in names}
    resources_with_href = []

    for name in names:
        manifest_path = _normalise_scorm_zip_path(name)
        if Path(manifest_path).name.lower() != "imsmanifest.xml":
            continue
        try:
            root = ElementTree.fromstring(package.read(name))
        except ElementTree.ParseError:
            return ""

        manifest_dir = str(Path(manifest_path).parent).replace("\\", "/")
        if manifest_dir == ".":
            manifest_dir = ""

        for resource in root.findall(".//{*}resource"):
            href = resource.get("href", "").strip()
            if not href:
                continue
            launch_path = _normalise_scorm_zip_path(f"{manifest_dir}/{href}" if manifest_dir else href)
            if not launch_path:
                continue
            is_sco = any(
                str(value).lower() == "sco"
                for key, value in resource.attrib.items()
                if key.lower().endswith("scormtype")
            )
            resources_with_href.append((is_sco, launch_path))

    for prefer_sco in (True, False):
        for is_sco, launch_path in resources_with_href:
            if is_sco != prefer_sco:
                continue
            if launch_path.lower() in available and launch_path.lower().endswith((".html", ".htm")):
                return launch_path

    for _, launch_path in resources_with_href:
        if launch_path.lower() in available:
            return launch_path
    return ""


def _safe_scorm_member_path(destination, member_name):
    cleaned = _normalise_scorm_zip_path(member_name)
    if not cleaned:
        return None
    target = (destination / cleaned).resolve()
    resolved_destination = destination.resolve()
    if target != resolved_destination and resolved_destination not in target.parents:
        return None
    return target


def _ensure_scorm_extracted(quiz):
    if quiz.package_type != "scorm" or not _scorm_uploaded_file_readable(quiz):
        raise Http404

    destination = (Path(settings.MEDIA_ROOT) / "scorm_runtime" / f"quiz_{quiz.id}").resolve()
    marker = destination / ".source"
    launch_marker = destination / ".launch"
    source_key = f"{quiz.file_name}:{quiz.file_size}:{quiz.updated_at.isoformat()}"

    if marker.exists() and marker.read_text(encoding="utf-8") == source_key:
        launch_path = launch_marker.read_text(encoding="utf-8") if launch_marker.exists() else "index.html"
        return destination, launch_path or "index.html"

    destination.mkdir(parents=True, exist_ok=True)
    for existing in sorted(destination.rglob("*"), key=lambda path: len(path.parts), reverse=True):
        if existing.is_file():
            existing.unlink()
        elif existing.is_dir() and existing != destination:
            try:
                existing.rmdir()
            except OSError:
                pass

    try:
        with quiz.uploaded_file.open("rb") as uploaded:
            with zipfile.ZipFile(uploaded) as package:
                launch_path = _manifest_launch_path(package)
                for member in package.infolist():
                    target = _safe_scorm_member_path(destination, member.filename)
                    if target is None:
                        continue
                    if member.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with package.open(member) as source, target.open("wb") as output:
                        output.write(source.read())

                if not launch_path:
                    html_files = [
                        _normalise_scorm_zip_path(name)
                        for name in package.namelist()
                        if _normalise_scorm_zip_path(name).lower().endswith((".html", ".htm"))
                    ]
                    index_file = next((name for name in html_files if Path(name).name.lower() == "index.html"), "")
                    launch_path = index_file or (html_files[0] if html_files else "")
    except zipfile.BadZipFile:
        raise Http404

    marker.write_text(source_key, encoding="utf-8")
    launch_marker.write_text(launch_path or "index.html", encoding="utf-8")
    return destination, launch_path or "index.html"


def _scorm_uploaded_file_readable(quiz):
    """True only when the quiz has an uploaded package that actually exists on disk."""
    if not quiz.uploaded_file:
        return False
    try:
        return quiz.uploaded_file.storage.exists(quiz.uploaded_file.name)
    except Exception:
        # Storage unreachable is not the same as the file being gone; say so.
        logger.warning("Could not check quiz package %s in storage", quiz.pk, exc_info=True)
        return False
