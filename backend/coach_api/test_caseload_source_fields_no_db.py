"""The caseload's Created_users read skips the heavy columns no reader uses."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from coach_api.caseload.infrastructure import profiles


class CaseloadSourceFieldsTests(TestCase):
    def test_heavy_plan_and_text_columns_are_not_loaded(self):
        fields = set(profiles.caseload_source_fields())
        for heavy in ("training_plan", "learning_plan", "free_courses", "modules", "weeks", "components"):
            self.assertNotIn(heavy, fields)

    def test_identity_schedule_and_contact_columns_are_still_loaded(self):
        fields = set(profiles.caseload_source_fields())
        for kept in (
            "id", "aptem_id", "learner_type", "username", "email", "programme_status",
            "start_date", "end_date", "learner_start_date", "learner_end_date",
            "apprenticeship_end_date", "practical_period_end_date", "employer",
            "organization", "coach_name", "coach_email",
        ):
            self.assertIn(kept, fields)

    def test_attach_passes_the_lean_field_list(self):
        rows = [SimpleNamespace(id=1, enrolment_id=11, aptem_id=None)]
        with patch.object(profiles, "fetch_source_schedule_rows", return_value=({}, {})) as fetch, \
                patch.object(profiles, "load_contracts_bulk", return_value={}), \
                patch("learner_api.learning_plan.install_canonical_training_plan_modules_bulk") as install:
            profiles.attach_caseload_source_rows(rows)
        fetch.assert_called_once_with(rows, fields=profiles.caseload_source_fields())
        install.assert_called_once_with([])
        self.assertIsNone(rows[0]._caseload_source)


class CaseloadReviewHistorySectionsTests(TestCase):
    columns = ("learner_id", "id", "aptem_review_id", "review_name", "review_type",
               "reviewer_name", "learner_name", "planned_scheduled_date", "completed_date",
               "status", "review_data", "extraction_status", "last_error")

    def run_history(self, **kwargs):
        from datetime import date
        from coach_api.caseload.application import dashboard
        with patch.object(dashboard, "connections") as connections, \
                patch.object(dashboard, "caseload_aptem_ids", return_value={7: 4321}):
            cursor = connections["default"].cursor.return_value.__enter__.return_value
            cursor.description = [(name,) for name in self.columns]
            cursor.fetchall.return_value = [
                (7, 1, "R-1", "Progress Review", "Progress Review", "Synthetic Coach", "Synthetic Learner",
                 None, date(2026, 9, 10), "Completed", {"aptem_learner_id": "4321"}, "complete", None),
            ]
            payload = dashboard.dashboard_review_history([SimpleNamespace(id=7)], **kwargs)
        return payload, cursor.execute.call_args.args[0]

    def test_default_read_keeps_the_captured_sections(self):
        payload, sql = self.run_history()
        self.assertNotIn("- 'sections'", sql)
        self.assertEqual(payload[7]["reviews"][0]["completedDate"], "2026-09-10")

    def test_dates_only_read_drops_sections_from_object_payloads_only(self):
        payload, sql = self.run_history(current_only=True, include_sections=False)
        self.assertIn("CASE WHEN jsonb_typeof(review_data) = 'object' THEN review_data - 'sections'", sql)
        self.assertIn("AS review_data", sql)
        self.assertEqual(payload[7]["reviews"][0]["status"], "completed")

    def test_full_caseload_asks_for_the_dates_only_read(self):
        import inspect
        from coach_api.caseload.api import views
        source = inspect.getsource(views.coach_caseload)
        self.assertIn("dashboard_review_history(\n                selected, current_only=True, include_sections=False,", source)

    def test_imported_review_history_endpoint_still_reads_sections(self):
        import inspect
        from coach_api.caseload.api import views
        source = inspect.getsource(views.coach_imported_review_history)
        self.assertNotIn("include_sections", source)


class CaseloadProfileQueryTests(TestCase):
    def test_caseload_joins_placements_and_skips_the_legacy_ksb_snapshot(self):
        import inspect
        source = inspect.getsource(profiles.fetch_caseload_learner_profiles)
        for relation in ("programme_record", "cohort_record", "group_record"):
            self.assertIn(f'"{relation}",', source)
        self.assertIn('LearnerProgressKsb.objects.defer("legacy_definition_snapshot")', source)

    def test_source_placements_are_resolved_in_one_batch(self):
        rows = [SimpleNamespace(id=1, username="Synthetic Learner")]
        with patch.object(profiles, "LearnerProfile") as model, \
                patch.object(profiles, "attach_caseload_source_rows") as attach, \
                patch.object(profiles, "learner_activity_events_relation_exists", return_value=False), \
                patch("learner_api.placement_links.with_placements") as batch:
            chain = model.objects.annotate.return_value.filter.return_value
            chain.prefetch_related.return_value.order_by.return_value = rows
            attach.side_effect = lambda selected: [setattr(row, "_caseload_source", None) for row in selected]
            self.assertEqual(profiles.fetch_caseload_learner_profiles("coach@example.invalid"), rows)
        prefetched = chain.prefetch_related.call_args.args
        for relation in ("programme_record", "cohort_record", "group_record"):
            self.assertIn(relation, prefetched)
        batch.assert_called_once_with([])


def _plan_profile(pk, enrolment_id, modules):
    return SimpleNamespace(pk=pk, enrolment_id=enrolment_id,
                           _prefetched_objects_cache={"plan_modules": modules})


def _plan_module(module_id, title, weeks):
    return SimpleNamespace(curriculum_module_id=module_id, module_title=title,
                           _prefetched_objects_cache={"weeks": weeks})


def _plan_week(week_id, title, component_ids):
    components = [SimpleNamespace(curriculum_component_id=ident) for ident in component_ids]
    return SimpleNamespace(curriculum_week_id=week_id, week_title=title,
                           _prefetched_objects_cache={"components": components})


class CaseloadPrefetchedPlanTests(TestCase):
    """The full caseload builds the compact plan from its prefetched tree
    instead of reading the hierarchy a second time."""

    def test_prefetched_tree_matches_the_bulk_reader(self):
        from learner_api import learning_plan

        profile = _plan_profile(5, 11, [
            _plan_module("M1", " Module one ", [
                _plan_week("W1", "Week one", ["C1", None, "C2"]),
                _plan_week(None, "No week", ["C9"]),
                _plan_week("W2", None, []),
            ]),
            _plan_module(None, "No module", []),
            _plan_module("M2", None, []),
        ])
        prefetched_source = SimpleNamespace(pk=11)
        plan = learning_plan.install_canonical_training_plan_from_prefetch(prefetched_source, profile)

        # The same tree as the bulk reader's LEFT JOIN rows (FKs make the
        # joins exact, so a missing week id only appears as a NULL row).
        # The two trailing columns are week/component status (NULL = visible).
        rows = [
            (5, 1, "M1", " Module one ", 10, "W1", "Week one", 100, "C1", None, None),
            (5, 1, "M1", " Module one ", 10, "W1", "Week one", 101, None, None, None),
            (5, 1, "M1", " Module one ", 10, "W1", "Week one", 102, "C2", None, None),
            (5, 1, "M1", " Module one ", 11, None, None, None, None, None, None),
            (5, 1, "M1", " Module one ", 12, "W2", None, None, None, None, None),
            (5, 2, None, None, None, None, None, None, None, None, None),
            (5, 3, "M2", None, None, None, None, None, None, None, None),
        ]
        cursor = MagicMock()
        cursor.__enter__.return_value.fetchall.return_value = rows
        connection = MagicMock()
        connection.cursor.return_value = cursor
        bulk_source = SimpleNamespace(pk=11)
        with patch.object(learning_plan, "connections", {"enrolment": connection}):
            learning_plan.install_canonical_training_plan_modules_bulk(
                [(bulk_source, SimpleNamespace(pk=5, enrolment_id=11))])

        self.assertEqual(plan, bulk_source._canonical_training_plan)
        self.assertEqual(prefetched_source._canonical_training_plan, plan)
        self.assertEqual(plan[0]["moduleTitle"], "Module one")
        self.assertEqual(plan[0]["weeks"][0]["components"], [{"componentId": "C1"}, {"componentId": "C2"}])

    def test_missing_prefetch_attaches_nothing(self):
        from learner_api.learning_plan import install_canonical_training_plan_from_prefetch

        source = SimpleNamespace(pk=11)
        no_cache = SimpleNamespace(pk=5, enrolment_id=11)
        self.assertIsNone(install_canonical_training_plan_from_prefetch(source, no_cache))
        week_without_components = SimpleNamespace(curriculum_week_id="W1", week_title="",
                                                  _prefetched_objects_cache={})
        partial = _plan_profile(5, 11, [_plan_module("M1", "", [week_without_components])])
        self.assertIsNone(install_canonical_training_plan_from_prefetch(source, partial))
        self.assertFalse(hasattr(source, "_canonical_training_plan"))

    def test_prefetched_tree_still_checks_ownership(self):
        from learner_api.learning_plan import install_canonical_training_plan_from_prefetch

        with self.assertRaises(ValueError):
            install_canonical_training_plan_from_prefetch(
                SimpleNamespace(pk=12), _plan_profile(5, 11, []))

    def test_attach_reads_the_hierarchy_only_for_rows_without_a_prefetch(self):
        prefetched = _plan_profile(5, 11, [])
        prefetched.id, prefetched.aptem_id = 5, None
        lean = SimpleNamespace(id=6, pk=6, enrolment_id=12, aptem_id=None)
        sources = {5: SimpleNamespace(pk=11), 6: SimpleNamespace(pk=12)}
        with patch.object(profiles, "fetch_source_schedule_rows", return_value=({}, {})), \
                patch.object(profiles, "load_contracts_bulk", return_value={}), \
                patch.object(profiles, "resolve_caseload_source_row",
                             side_effect=lambda row, **_: sources[row.id]), \
                patch("learner_api.learning_plan.install_canonical_training_plan_modules_bulk") as install:
            profiles.attach_caseload_source_rows([prefetched, lean])
        install.assert_called_once_with([(sources[6], lean)])
        self.assertEqual(sources[5]._canonical_training_plan, [])

    def test_caseload_plan_prefetch_loads_only_ids_and_titles(self):
        # Statuses ride the same curriculum join: pacing hides inactive
        # weeks/components the way learner detail does.
        prefetches = profiles.caseload_plan_prefetches()
        self.assertEqual(
            [item.prefetch_through for item in prefetches],
            ["plan_modules", "plan_modules__weeks", "plan_modules__weeks__components"],
        )
        loaded = [item.queryset.query.deferred_loading for item in prefetches]
        self.assertEqual(loaded[0], ({"id", "learner", "curriculum_module", "curriculum_module__title"}, False))
        self.assertEqual(loaded[1], ({"id", "plan_module", "curriculum_week", "curriculum_week__title",
                                      "curriculum_week__status"}, False))
        self.assertEqual(loaded[2], (
            {"id", "plan_week", "curriculum_component", "curriculum_component__title",
             "curriculum_component__status"}, False))


class CaseloadCurriculumKsbsTests(TestCase):
    """Programme KSB lists are read once per programme for the full caseload."""

    def test_one_read_per_programme_and_own_copy_per_learner(self):
        from coach_api.caseload.application import serializers

        first = SimpleNamespace(standard_ref="", programme_id="P1")
        second = SimpleNamespace(standard_ref=None, programme_id="P1")
        third = SimpleNamespace(standard_ref="", programme_id="",
                                _caseload_source=SimpleNamespace(programme_id="P2"))
        items = {"P1": [{"code": "K1"}], "P2": [{"code": "S1"}]}
        with patch("learner_api.active_users._fetch_ksb_items_for_programme",
                   side_effect=lambda programme_id: items[programme_id]) as fetch:
            result = serializers.caseload_curriculum_ksbs([first, second, third])
        self.assertEqual([call.args[0] for call in fetch.call_args_list], ["P1", "P2"])
        self.assertEqual(result[id(first)], [{"code": "K1"}])
        self.assertEqual(result[id(second)], [{"code": "K1"}])
        self.assertEqual(result[id(third)], [{"code": "S1"}])
        self.assertIsNot(result[id(first)], result[id(second)])
        self.assertIsNot(result[id(first)][0], result[id(second)][0])

    def test_pinned_and_programmeless_learners_keep_the_per_learner_path(self):
        from coach_api.caseload.application import serializers

        pinned = SimpleNamespace(standard_ref="ST0596", programme_id="P1")
        no_programme = SimpleNamespace(standard_ref="", programme_id="",
                                       _caseload_source=SimpleNamespace(programme_id=""))
        with patch("learner_api.active_users._fetch_ksb_items_for_programme") as fetch:
            result = serializers.caseload_curriculum_ksbs([pinned, no_programme])
        fetch.assert_not_called()
        self.assertEqual(result, {})

    def test_full_caseload_hands_the_items_to_the_serializer(self):
        import inspect
        from coach_api.caseload.api import views as caseload_views

        source = inspect.getsource(caseload_views)
        self.assertIn("ksbs_by_row = caseload_curriculum_ksbs(rows)", source)
        self.assertIn("curriculum_ksbs=ksbs_by_row.get(id(row))", source)


class _FakeComponentsDb:
    """``SELECT id, expected_otjh ... WHERE id = ANY(ids)`` over a fixed table."""

    def __init__(self, table, *, fail=False):
        self.table, self.fail, self.reads = table, fail, 0

    def cursor(self):
        db = self
        cursor = MagicMock()
        inner = cursor.__enter__.return_value

        def execute(sql, params):
            from django.db import DatabaseError
            db.reads += 1
            if db.fail:
                raise DatabaseError("unavailable")
            inner.fetchall.return_value = [
                (ident, db.table[ident]) for ident in params[0] if ident in db.table
            ]
        inner.execute.side_effect = execute
        return cursor


class CaseloadExpectedOtjhBatchTests(TestCase):
    """One expected-OTJH read serves the caseload with each learner's own result."""

    def _rows(self):
        def entry(pk, ref, kind="component", quiz_ref=None, attempt=None):
            return SimpleNamespace(pk=pk, kind=kind, component_ref=ref, quiz_ref=quiz_ref, attempt=attempt)
        first = SimpleNamespace(_prefetched_objects_cache={"progress_entries": [
            entry(1, " C1 "), entry(2, "C2"), entry(3, None, kind="quiz_reading", quiz_ref="Q", attempt=2)]})
        second = SimpleNamespace(_prefetched_objects_cache={"progress_entries": [entry(4, "C3"), entry(5, "")]})
        return [first, second, SimpleNamespace()]

    def _compare(self, connections, learner_ids, shared=None):
        from coach_api.caseload.application import otjh

        with patch.object(otjh, "connections", connections), \
                patch.object(otjh, "_shared_expected_otjh", return_value=shared):
            batch = otjh.caseload_expected_otjh_batch(self._rows())
            batched = [otjh.expected_otjh_from_batch(batch, ids) for ids in learner_ids]
        with patch.object(otjh, "connections", connections), \
                patch.object(otjh, "_shared_expected_otjh", return_value=shared):
            own = [otjh.curriculum_expected_otjh_by_component_id(ids) for ids in learner_ids]
        return batch, batched, own

    def test_batch_collects_every_id_the_entries_can_name(self):
        from coach_api.caseload.application import otjh

        with patch.object(otjh, "_shared_expected_otjh", return_value=None):
            batch = otjh.caseload_expected_otjh_batch(self._rows())
        self.assertEqual(batch.ids, {"C1", "C2", "C3", "quiz-reading:Q:2"})

    def test_alias_reads_match_each_learners_own_read(self):
        default = _FakeComponentsDb({"C1": 1.5, "C2": None})
        enrolment = _FakeComponentsDb({"C3": 2.0, "C2": 4.0})
        learner_ids = [["C1", "C2", ""], ["C3"], ["C2"], []]
        batch, batched, own = self._compare({"default": default, "enrolment": enrolment}, learner_ids)
        self.assertEqual(batched, own)
        self.assertEqual(batched[0], {"C1": 1.5})
        self.assertEqual(batched[1], {"C3": 2.0})

    def test_failed_alias_falls_through_like_the_own_read(self):
        default = _FakeComponentsDb({}, fail=True)
        enrolment = _FakeComponentsDb({"C1": 3.0})
        _batch, batched, own = self._compare({"default": default, "enrolment": enrolment}, [["C1"], ["C3"]])
        self.assertEqual(batched, own)
        self.assertEqual(batched, [{"C1": 3.0}, {}])

    def test_shared_cache_values_match_each_learners_own_read(self):
        shared = {"C1": 1.0, "C2": None, "C3": 0.5}
        _batch, batched, own = self._compare({}, [["C1", "C2"], ["C3"]], shared=shared)
        self.assertEqual(batched, own)

    def test_one_read_per_alias_for_the_whole_caseload(self):
        from coach_api.caseload.application import otjh

        default = _FakeComponentsDb({"C1": 1.0})
        enrolment = _FakeComponentsDb({"C3": 2.0})
        with patch.object(otjh, "connections", {"default": default, "enrolment": enrolment}), \
                patch.object(otjh, "_shared_expected_otjh", return_value=None):
            batch = otjh.caseload_expected_otjh_batch(self._rows())
            self.assertEqual(default.reads + enrolment.reads, 0)
            otjh.expected_otjh_from_batch(batch, ["C1"])
            self.assertEqual((default.reads, enrolment.reads), (1, 0))
            for ids in (["C1", "C2"], ["C3"], ["C3"]):
                otjh.expected_otjh_from_batch(batch, ids)
        self.assertEqual((default.reads, enrolment.reads), (1, 1))

    def test_ids_the_batch_did_not_read_keep_the_learners_own_read(self):
        from coach_api.caseload.application import otjh

        with patch.object(otjh, "_shared_expected_otjh", return_value={}):
            batch = otjh.caseload_expected_otjh_batch(self._rows())
        self.assertIsNone(otjh.expected_otjh_from_batch(batch, ["C1", "C9"]))
        self.assertIsNone(otjh.expected_otjh_from_batch(None, ["C1"]))
        with patch.object(otjh, "_shared_expected_otjh") as shared:
            self.assertIsNone(otjh.caseload_expected_otjh_batch([SimpleNamespace()]))
        shared.assert_not_called()

    def test_full_caseload_hands_the_batch_to_the_serializer(self):
        import inspect
        from coach_api.caseload.api import views as caseload_views
        from coach_api.caseload.application import serializers

        self.assertIn("expected_otjh_batch = caseload_expected_otjh_batch(rows)", inspect.getsource(caseload_views))
        self.assertIn("expected_otjh_batch=expected_otjh_batch", inspect.getsource(caseload_views))
        self.assertIn("expected_otjh_from_batch(", inspect.getsource(serializers.serialize_caseload_learner))


class _FakeProgressDb:
    """The retake-choice reads over fixed (learner_id, id, mode, previous) rows."""

    vendor = "postgresql"

    def __init__(self, table):
        self.table, self.reads = table, 0

    def cursor(self):
        db = self
        cursor = MagicMock()
        inner = cursor.__enter__.return_value

        def execute(sql, params):
            db.reads += 1
            if sql.lstrip().startswith("SELECT learner_id"):
                inner.fetchall.return_value = [row for row in db.table if row[0] in params]
            else:
                learner_id, ids = params[0], params[1:]
                inner.fetchall.return_value = [
                    row[1:] for row in db.table if row[0] == learner_id and row[1] in ids]
        inner.execute.side_effect = execute
        return cursor


class CaseloadRetakeTimeChoicesTests(TestCase):
    """One retake-choice read serves the caseload with each learner's own result."""

    table = [
        (7, 1, "add", "600"), (7, 2, "keep", None), (7, 99, "new", None),
        (8, 3, "retry", "120"), (9, 5, "add", "60"),
    ]

    def _profile(self, pk, entries):
        from learner_api.models import LearnerProfile, LearnerProgressEntry

        profile = LearnerProfile(pk=pk)
        rows = []
        for ident, kind, deleted in entries:
            entry = LearnerProgressEntry(
                pk=ident, learner_id=pk, kind=kind, component_ref=f"C{ident}",
                component_title=f"Component {ident}",
                deleted_at="2026-12-01T00:00:00Z" if deleted else None)
            entry._state.db, entry._state.adding = "enrolment", False
            entry._prefetched_objects_cache = {"ksb_links": [], "quiz_answers": []}
            rows.append(entry)
        profile._state.db = "enrolment"
        profile._prefetched_objects_cache = {"progress_entries": rows}
        return profile

    def _rows(self):
        return [
            self._profile(7, [(1, "component", False), (2, "component", False), (4, "component", True)]),
            self._profile(8, [(3, "component", False), (6, "activity_event", False)]),
            self._profile(10, []),
        ]

    def test_batched_choices_match_each_learners_own_read(self):
        import learner_api.models as learner_models

        db = _FakeProgressDb(self.table)
        with patch.object(learner_models, "connections", {"enrolment": db}):
            own = [row.training_plan_progress for row in self._rows()]
        self.assertEqual(db.reads, 2)
        with patch.object(learner_models, "connections", {"enrolment": db}), \
                patch.object(profiles, "connections", {"enrolment": db}):
            rows = self._rows()
            profiles.install_caseload_retake_time_choices([*rows, SimpleNamespace()])
            self.assertEqual(db.reads, 3)
            batched = [row.training_plan_progress for row in rows]
        self.assertEqual(db.reads, 3)
        self.assertEqual(batched, own)
        self.assertEqual(
            [(r["componentId"], r.get("retakeTimeChoice"), r.get("retakePreviousSeconds")) for r in batched[0]],
            [("C1", "add", 600.0), ("C2", "keep", None)])
        self.assertEqual(batched[1][0]["retakeTimeChoice"], "retry")
        self.assertEqual(rows[0]._retake_time_choices[99], ("new", None))
        self.assertFalse(hasattr(rows[2], "_retake_time_choices"))

    def test_rows_without_prefetched_entries_are_left_alone(self):
        db = _FakeProgressDb(self.table)
        with patch.object(profiles, "connections", {"enrolment": db}):
            profiles.install_caseload_retake_time_choices([SimpleNamespace(pk=7)])
        self.assertEqual(db.reads, 0)

    def test_full_caseload_installs_the_choices_before_serializing(self):
        import inspect
        from coach_api.caseload.api import views as caseload_views

        source = inspect.getsource(caseload_views)
        self.assertLess(source.index("install_caseload_retake_time_choices(rows)"),
                        source.index("serialize_caseload_learner(\n"))
