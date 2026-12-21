"""Coach domain boundary: pure owners, and views keeps its old exports.

The coach views module is being split into feature owners
(coach_api/<feature>/domain, ...). These checks keep every domain layer pure
(standard library and other coach domain modules only; model imports are allowed
for type annotations under TYPE_CHECKING) and keep every name that other code
imports from coach_api.views pointing at the same object.
"""
import ast
import sys
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
COACH = BACKEND / "coach_api"
DOMAIN_FILES = sorted(path for path in COACH.glob("*/domain/*.py"))
LAYER_FILES = sorted(
    path for layer in ("domain", "application", "infrastructure", "api")
    for path in COACH.glob(f"*/{layer}/*.py")
)


def _is_domain_module(module):
    parts = module.split(".")
    return len(parts) >= 3 and parts[0] == "coach_api" and parts[2] == "domain"


def _runtime_nodes(tree):
    """Every node except the body of `if TYPE_CHECKING:` blocks."""
    skipped = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            for child in node.body:
                skipped.update(id(item) for item in ast.walk(child))
    return [node for node in ast.walk(tree) if id(node) not in skipped]


def _imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in _runtime_nodes(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                yield "." * node.level + (node.module or "")
            else:
                yield node.module or ""


class SharedDomainBoundaryTests(unittest.TestCase):
    def test_domain_modules_import_only_the_standard_library_and_each_other(self):
        stdlib = set(sys.stdlib_module_names) | {"__future__"}
        self.assertTrue(DOMAIN_FILES)
        for path in DOMAIN_FILES:
            for module in _imported_modules(path):
                with self.subTest(file=str(path.relative_to(COACH)), module=module):
                    self.assertFalse(module.startswith("."), "use absolute imports")
                    allowed = module.split(".")[0] in stdlib or _is_domain_module(module)
                    self.assertTrue(allowed, f"{path.name} imports {module}")

    def test_views_reexports_the_same_objects(self):
        import importlib

        from coach_api import views
        from coach_api._moved_modules import MOVED, MOVED_SPLITS

        whole_modules = set(MOVED.values()) | MOVED_SPLITS
        for path in LAYER_FILES:
            if path.name == "__init__.py":
                continue
            if ".".join(path.relative_to(BACKEND).with_suffix("").parts) in whole_modules:
                continue  # moved whole from the coach_api root; never part of views
            owner = importlib.import_module(".".join(path.relative_to(BACKEND).with_suffix("").parts))
            names = [
                node.name if not isinstance(node, ast.Assign) else node.targets[0].id
                for node in ast.parse(path.read_text(encoding="utf-8")).body
                if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.Assign))
            ]
            for name in names:
                with self.subTest(owner=owner.__name__, name=name):
                    self.assertIs(getattr(views, name), getattr(owner, name))

    def test_old_root_module_names_are_the_moved_modules(self):
        import importlib

        from coach_api._moved_modules import MOVED

        for old, new in sorted(MOVED.items()):
            with self.subTest(old=old):
                self.assertFalse((COACH / f"{old}.py").exists(), "the root file must be gone")
                self.assertIs(importlib.import_module(f"coach_api.{old}"), importlib.import_module(new))

    def test_views_no_longer_defines_the_moved_helpers(self):
        tree = ast.parse((BACKEND / "coach_api" / "views.py").read_text(encoding="utf-8"))
        defined = {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.ClassDef))}
        for moved in ("clean_text", "to_decimal", "percentage", "parse_date_value", "format_date",
                      "normalize_program_status", "serialize_learner", "derive_ksb_status",
                      "build_monthly_activity_item", "curriculum_monthly_target_hours",
                      "serialize_attendance_learner", "build_attendance_metrics_from_detail_rows",
                      "build_timetable_event", "calendar_idempotency_key", "public_graph_sync_warning",
                      "meeting_summary_plain_text", "coach_meeting_transcript_text", "MeetingSummaryContext",
                      "load_env_file", "fetch_caseload_rows", "fetch_attendance_data",
                      "build_ksb_completed_details", "serialize_absence_report",
                      "microsoft_graph_request", "collect_generated_timetable", "reserve_coach_calendar_booking",
                      "ensure_coach_meeting_summary", "coach_caseload", "coach_attendance", "coach_timetable",
                      "coach_marking_queue", "coach_directory", "coach_absence_reports"):
            with self.subTest(name=moved):
                self.assertNotIn(moved, defined)

    def test_views_is_only_a_facade(self):
        # New coach code belongs in coach_api/<context>/{domain,application,infrastructure,api}/.
        tree = ast.parse((BACKEND / "coach_api" / "views.py").read_text(encoding="utf-8"))
        defined = [node.name for node in tree.body
                   if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
        self.assertEqual(defined, [])

    def test_patching_views_reaches_the_owner_module_and_restores_it(self):
        from unittest import mock

        from coach_api import views
        from coach_api.caseload.api import views as caseload_views
        from coach_api.timetable.application import generated

        original = views.collect_generated_timetable
        with mock.patch("coach_api.views.collect_generated_timetable") as fake:
            self.assertIs(generated.collect_generated_timetable, fake)
        self.assertIs(generated.collect_generated_timetable, original)

        # An imported dependency shared by views and its owners is patched everywhere it is the same object.
        original_timezone = views.timezone
        with mock.patch.object(views, "timezone") as fake_timezone:
            self.assertIs(caseload_views.timezone, fake_timezone)
        self.assertIs(caseload_views.timezone, original_timezone)


if __name__ == "__main__":
    unittest.main()
