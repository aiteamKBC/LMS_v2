"""Phase-1 writer integration checks.

Run only against the disposable Neon branch through the repository's guarded
``USE_SECURITY_TEST_BRANCH`` mode.  These tests intentionally exercise real
PostgreSQL transactions, row locks, FK constraints and unique positions.
"""

from __future__ import annotations

import copy
import json
import threading
import unittest
import uuid
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.db import close_old_connections, connections
from django.test import RequestFactory, TestCase

from curriculum_api.models import (
    ModuleAuthoringComponent,
    ModuleAuthoringModule,
    ModuleAuthoringWeek,
)
from learner_api.models import (
    EnrolmentUser,
    LearnerProfile,
    LearnerProgressEntry,
    LearnerTrainingPlanComponent,
    LearnerTrainingPlanModule,
    LearnerTrainingPlanWeek,
)
from learner_api.training_plan_writes import (
    TrainingPlanAuthorization,
    TrainingPlanAuthorizationError,
    TrainingPlanDependencyConflict,
    TrainingPlanValidationError,
    TrainingPlanVersionConflict,
    empty_training_plan_version,
    reconcile_training_plan,
    training_plan_snapshot,
)
from learner_api import learning_plan as learning_plan_editor


DB = "enrolment"


def _require_guarded_postgres():
    database = connections[DB]
    if database.vendor != "postgresql":
        raise AssertionError("Training-plan integration tests require PostgreSQL.")
    if settings.USE_SECURITY_TEST_BRANCH:
        return
    expected_directory = getattr(settings, 'DISPOSABLE_POSTGRES_DATA_DIRECTORY', None)
    config = database.settings_dict
    if not (settings.USE_DISPOSABLE_POSTGRES_TEST and expected_directory
            and config.get('HOST') in {'127.0.0.1', 'localhost'}
            and str(config.get('NAME', '')).startswith('test_')):
        raise AssertionError("Refusing writes outside a verified disposable PostgreSQL test database.")
    with database.cursor() as cursor:
        cursor.execute("SELECT host(inet_server_addr()), current_database(), "
                       "current_setting('data_directory'), current_setting('neon.branch_id', true)")
        host, name, directory, branch = cursor.fetchone()
    if (host != '127.0.0.1' or name != config['NAME'] or branch
            or Path(directory).resolve() != Path(expected_directory).resolve()):
        raise AssertionError("The PostgreSQL server does not match the verified disposable cluster.")


def _seed_local_curriculum():
    """Two programmes and a complete two-week hierarchy in the disposable DB."""
    suffix = uuid.uuid4().hex
    modules = [f"PLAN-MODULE-{suffix}-{part}" for part in ('A', 'B')]
    programmes = [f"PLAN-PROGRAMME-{suffix}-{part}" for part in ('A', 'B')]
    weeks = [f"PLAN-WEEK-{suffix}-{part}" for part in (1, 2)]
    components = [f"PLAN-COMPONENT-{suffix}-{part}" for part in range(3)]
    with connections[DB].cursor() as cursor:
        for module, programme in zip(modules, programmes):
            cursor.execute("INSERT INTO curriculum.programmes (programme_id, name) VALUES (%s, %s)",
                           [programme, programme])
            cursor.execute("INSERT INTO curriculum.modules (module_catalogue_id, programme_id, title, status) "
                           "VALUES (%s, %s, %s, 'active')", [module, programme, module])
        for position, week in enumerate(weeks):
            cursor.execute("INSERT INTO curriculum.weeks "
                           "(id, module_catalogue_id, week_number, display_order, title, status) "
                           "VALUES (%s, %s, %s, %s, %s, 'active')",
                           [week, modules[0], position + 1, position, week])
        for position, component in enumerate(components):
            cursor.execute("INSERT INTO curriculum.components "
                           "(id, module_catalogue_id, week_id, type, title, display_order, status) "
                           "VALUES (%s, %s, %s, 'reading', %s, %s, 'active')",
                           [component, modules[0], weeks[0 if position < 2 else 1], component, position])
    return modules, programmes, weeks, components


def _payload_for(learner_id: int):
    modules = list(
        LearnerTrainingPlanModule._base_manager.using(DB)
        .filter(learner_id=learner_id)
        .order_by("position", "id")
    )
    weeks = list(
        LearnerTrainingPlanWeek._base_manager.using(DB)
        .filter(plan_module_id__in=[row.id for row in modules])
        .order_by("position", "id")
    )
    components = list(
        LearnerTrainingPlanComponent._base_manager.using(DB)
        .filter(plan_week_id__in=[row.id for row in weeks])
        .order_by("position", "id")
    )
    weeks_by_module = defaultdict(list)
    components_by_week = defaultdict(list)
    for week in weeks:
        weeks_by_module[week.plan_module_id].append(week)
    for component in components:
        components_by_week[component.plan_week_id].append(component)
    return [
        {
            "moduleId": module.curriculum_module_id,
            "weeks": [
                {
                    "weekId": week.curriculum_week_id,
                    "components": [
                        {"componentId": component.curriculum_component_id}
                        for component in components_by_week[week.id]
                    ],
                }
                for week in weeks_by_module[module.id]
            ],
        }
        for module in modules
    ]


class CanonicalTrainingPlanWriterPostgresTests(TestCase):
    databases = {'default', DB}

    @classmethod
    def setUpClass(cls):
        _require_guarded_postgres()
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        if settings.USE_DISPOSABLE_POSTGRES_TEST:
            _seed_local_curriculum()
        components = list(
            ModuleAuthoringComponent.objects.using(DB)
            .order_by("module_catalogue_id", "week_id", "display_order", "id")
            .values("id", "week_id", "module_catalogue_id")[:10000]
        )
        by_module = defaultdict(lambda: defaultdict(list))
        for component in components:
            by_module[component["module_catalogue_id"]][component["week_id"]].append(
                component["id"]
            )
        eligible_modules = {
            row["module_catalogue_id"]: row["programme_id"]
            for row in ModuleAuthoringModule.objects.using(DB)
            .filter(module_catalogue_id__in=by_module)
            .exclude(programme_id=None)
            .values("module_catalogue_id", "programme_id")
        }
        candidate = next(
            (
                item for item in by_module.items()
                if item[0] in eligible_modules
                and len(item[1]) >= 2
                and max(map(len, item[1].values())) >= 2
            ),
            None,
        )
        if candidate is None:
            raise AssertionError("The isolated PostgreSQL snapshot has no suitable Curriculum hierarchy.")
        cls.module_id, week_map = candidate
        cls.week_ids = list(week_map)[:2]
        component_week = next(week_id for week_id, values in week_map.items() if len(values) >= 2)
        if component_week != cls.week_ids[0]:
            cls.week_ids.remove(component_week)
            cls.week_ids.insert(0, component_week)
        cls.component_ids = list(week_map[cls.week_ids[0]])[:2]

        module_record = ModuleAuthoringModule.objects.using(DB).get(pk=cls.module_id)
        other = (
            ModuleAuthoringModule.objects.using(DB)
            .exclude(pk=cls.module_id)
            .exclude(programme_id=module_record.programme_id)
            .exclude(programme_id=None)
            .first()
        )
        if other is None:
            raise AssertionError("The isolated snapshot needs at least two Curriculum modules.")
        cls.other_module_id = other.pk
        cls.module_programme_id = module_record.programme_id
        cls.other_programme_id = other.programme_id

        suffix = uuid.uuid4().hex
        cls.learner = LearnerProfile._base_manager.using(DB).create(
            full_name="Phase One Writer Test",
            email=f"phase1-writer-{suffix}@example.invalid",
            phone_number="",
            lifecycle_status="active",
            learner_type="commercial",
            programme_status="",
            programme_id=None,
        )
        cls.placed_learner = LearnerProfile._base_manager.using(DB).create(
            full_name="Phase One Cross Programme Test",
            email=f"phase1-cross-{suffix}@example.invalid",
            phone_number="",
            lifecycle_status="active",
            learner_type="commercial",
            programme_status="",
            programme_id=cls.module_programme_id,
        )
        # The canonical editor deliberately defers the retired JSON plan and
        # summary columns. Its source fixture must not recreate those columns.
        source_values = dict(username="Phase Two Editor Test",
            email=f"phase2-editor-{suffix}@example.invalid", learner_type="commercial",
            programme_status="Active", programme_id=cls.module_programme_id)
        if settings.USE_DISPOSABLE_POSTGRES_TEST:
            source_values['uuid'] = uuid.uuid4()
            source_values['free_courses'] = '[]'
            with connections[DB].cursor() as cursor:
                columns = ','.join(connections[DB].ops.quote_name(
                    EnrolmentUser._meta.get_field(name).column) for name in source_values)
                cursor.execute(f'INSERT INTO enrolment."Created_users" ({columns}) '
                               f'VALUES ({",".join(["%s"] * len(source_values))}) RETURNING id',
                               list(source_values.values()))
                cls.editor_source = EnrolmentUser(pk=cursor.fetchone()[0], **source_values)
        else:
            cls.editor_source = EnrolmentUser.all_learners.using(DB).create(**source_values)
        cls.editor_learner = LearnerProfile._base_manager.using(DB).create(
            enrolment_id=cls.editor_source.pk,
            full_name="Phase Two Editor Test",
            email=f"phase2-editor-profile-{suffix}@example.invalid",
            phone_number="",
            lifecycle_status="active",
            learner_type="commercial",
            programme_status="Active",
            programme_id=None,
        )

    def _auth(self, learner=None):
        return TrainingPlanAuthorization.for_learner((learner or self.learner).id)

    def _tree(self):
        return [
            {
                "moduleId": self.module_id,
                "weeks": [
                    {
                        "weekId": self.week_ids[0],
                        "components": [
                            {"componentId": self.component_ids[0]},
                            {"componentId": self.component_ids[1]},
                        ],
                    },
                    {"weekId": self.week_ids[1], "components": []},
                ],
            }
        ]

    def test_current_reconcile_and_reorder_preserve_retired_assignment_tree(self):
        from django.utils import timezone
        first = reconcile_training_plan(self.learner.id, self._tree(), authorization=self._auth())
        retired_id = first.plan[0]['id']
        before = list(LearnerTrainingPlanWeek._base_manager.using(DB).filter(
            plan_module_id=retired_id).values())
        LearnerTrainingPlanModule._base_manager.using(DB).filter(pk=retired_id).update(retired_at=timezone.now())
        retired = LearnerTrainingPlanModule._base_manager.using(DB).get(pk=retired_id)
        for reorder in (False, True):
            current = reconcile_training_plan(self.learner.id, self._tree(), authorization=self._auth(), reorder=reorder)
            self.assertEqual(len(current.plan), 1)
            self.assertNotEqual(current.plan[0]['id'], retired_id)
            self.assertNotEqual(current.plan[0]['position'], retired.position)
            self.assertEqual(list(LearnerTrainingPlanWeek._base_manager.using(DB).filter(
                plan_module_id=retired_id).values()), before)
            self.assertEqual(LearnerTrainingPlanModule._base_manager.using(DB).get(pk=retired_id).retired_at,
                             retired.retired_at)

    def test_initial_create_repeat_update_and_stable_ids(self):
        first = reconcile_training_plan(self.learner.id, self._tree(), authorization=self._auth())
        first_ids = (
            first.plan[0]["id"],
            first.plan[0]["weeks"][0]["id"],
            first.plan[0]["weeks"][0]["components"][0]["id"],
        )
        self.assertTrue(first.changed)
        self.assertEqual(first.changes["modules"]["created"], 1)

        repeated = reconcile_training_plan(
            self.learner.id,
            self._tree(),
            authorization=self._auth(),
            expected_version=first.plan_version,
        )
        repeated_ids = (
            repeated.plan[0]["id"],
            repeated.plan[0]["weeks"][0]["id"],
            repeated.plan[0]["weeks"][0]["components"][0]["id"],
        )
        self.assertFalse(repeated.changed)
        self.assertEqual(repeated.plan_version, first.plan_version)
        self.assertEqual(repeated_ids, first_ids)

        updated_tree = self._tree()
        updated_tree.append({"moduleId": self.other_module_id, "weeks": []})
        updated = reconcile_training_plan(
            self.learner.id,
            updated_tree,
            authorization=self._auth(),
            expected_version=repeated.plan_version,
        )
        self.assertEqual(updated.plan[0]["id"], first_ids[0])
        self.assertEqual(updated.plan[0]["weeks"][0]["id"], first_ids[1])
        self.assertEqual(updated.plan[0]["weeks"][0]["components"][0]["id"], first_ids[2])
        self.assertEqual(updated.changes["modules"]["created"], 1)

    def test_module_week_component_insert_reorder_and_remove_preserve_ids(self):
        created = reconcile_training_plan(self.learner.id, self._tree(), authorization=self._auth())
        original_module_id = created.plan[0]["id"]
        original_week_ids = [row["id"] for row in created.plan[0]["weeks"]]
        original_component_ids = [
            row["id"] for row in created.plan[0]["weeks"][0]["components"]
        ]

        reordered = self._tree()
        reordered[0]["weeks"].reverse()
        reordered[0]["weeks"][1]["components"].reverse()
        reordered.insert(0, {"moduleId": self.other_module_id, "weeks": []})
        result = reconcile_training_plan(
            self.learner.id,
            reordered,
            authorization=self._auth(),
            expected_version=created.plan_version,
            reorder=True,
        )
        retained = next(row for row in result.plan if row["moduleId"] == self.module_id)
        self.assertEqual(retained["id"], original_module_id)
        self.assertEqual(
            {row["id"] for row in retained["weeks"]}, set(original_week_ids)
        )
        component_week = next(row for row in retained["weeks"] if row["weekId"] == self.week_ids[0])
        self.assertEqual(
            [row["id"] for row in component_week["components"]],
            list(reversed(original_component_ids)),
        )
        self.assertGreater(result.changes["weeks"]["moved"], 0)
        self.assertGreater(result.changes["components"]["moved"], 0)

        removal = [
            {
                "moduleId": self.module_id,
                "weeks": [{"weekId": self.week_ids[0], "components": []}],
            }
        ]
        removed = reconcile_training_plan(
            self.learner.id,
            removal,
            authorization=self._auth(),
            expected_version=result.plan_version,
        )
        self.assertEqual(removed.plan[0]["id"], original_module_id)
        self.assertEqual(removed.changes["modules"]["deleted"], 1)
        self.assertEqual(removed.changes["weeks"]["deleted"], 1)
        self.assertEqual(removed.changes["components"]["deleted"], 2)

    def test_modules_without_weeks_weeks_without_components_and_empty_plan(self):
        no_weeks = [{"moduleId": self.other_module_id, "weeks": []}]
        created = reconcile_training_plan(self.learner.id, no_weeks, authorization=self._auth())
        self.assertEqual(created.plan[0]["weeks"], [])

        no_components = [
            {
                "moduleId": self.module_id,
                "weeks": [{"weekId": self.week_ids[0], "components": []}],
            }
        ]
        updated = reconcile_training_plan(
            self.learner.id,
            no_components,
            authorization=self._auth(),
            expected_version=created.plan_version,
        )
        self.assertEqual(updated.plan[0]["weeks"][0]["components"], [])

        emptied = reconcile_training_plan(
            self.learner.id,
            [],
            authorization=self._auth(),
            expected_version=updated.plan_version,
        )
        self.assertEqual(emptied.plan, ())

    def test_nullable_placement_and_cross_programme_assignments(self):
        self.assertIsNone(self.learner.programme_id)
        nullable = reconcile_training_plan(
            self.learner.id,
            [{"moduleId": self.module_id, "weeks": []}],
            authorization=self._auth(),
        )
        self.assertEqual(nullable.plan[0]["moduleId"], self.module_id)

        cross = reconcile_training_plan(
            self.placed_learner.id,
            [{"moduleId": self.other_module_id, "weeks": []}],
            authorization=self._auth(self.placed_learner),
        )
        self.assertEqual(cross.plan[0]["moduleId"], self.other_module_id)
        self.assertNotEqual(self.placed_learner.programme_id, self.other_programme_id)

    def test_invalid_fk_hierarchy_duplicate_and_unauthorized_roll_back(self):
        initial = reconcile_training_plan(self.learner.id, self._tree(), authorization=self._auth())
        before = _payload_for(self.learner.id)

        cases = (
            (
                [{"moduleId": "missing-phase1-module", "weeks": []}],
                "unknown_curriculum_assignment",
            ),
            (
                [{"moduleId": self.other_module_id, "weeks": [{"weekId": self.week_ids[0], "components": []}]}],
                "invalid_curriculum_hierarchy",
            ),
            (
                [self._tree()[0], self._tree()[0]],
                "duplicate_module_assignment",
            ),
        )
        for payload, code in cases:
            with self.subTest(code=code):
                with self.assertRaises(TrainingPlanValidationError) as caught:
                    reconcile_training_plan(
                        self.learner.id,
                        payload,
                        authorization=self._auth(),
                        expected_version=initial.plan_version,
                    )
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(_payload_for(self.learner.id), before)

        with self.assertRaises(TrainingPlanAuthorizationError):
            reconcile_training_plan(
                self.learner.id,
                [],
                authorization=TrainingPlanAuthorization.for_learner(self.placed_learner.id),
            )
        self.assertEqual(_payload_for(self.learner.id), before)

    def test_stale_version_is_rejected_after_locked_version_check(self):
        empty = reconcile_training_plan(self.learner.id, [], authorization=self._auth())
        first = reconcile_training_plan(
            self.learner.id,
            [{"moduleId": self.module_id, "weeks": []}],
            authorization=self._auth(),
            expected_version=empty.plan_version,
        )
        with self.assertRaises(TrainingPlanVersionConflict) as caught:
            reconcile_training_plan(
                self.learner.id,
                [{"moduleId": self.other_module_id, "weeks": []}],
                authorization=self._auth(),
                expected_version=empty.plan_version,
            )
        self.assertEqual(caught.exception.code, "stale_plan_version")
        self.assertEqual(caught.exception.details["currentPlanVersion"], first.plan_version)
        self.assertEqual(_payload_for(self.learner.id), [{"moduleId": self.module_id, "weeks": []}])

    def test_position_gaps_survive_normal_reconcile_and_explicit_reorder_is_id_stable(self):
        payload = [
            {"moduleId": self.module_id, "weeks": []},
            {"moduleId": self.other_module_id, "weeks": []},
        ]
        created = reconcile_training_plan(self.learner.id, payload, authorization=self._auth())
        stable_ids = [row["id"] for row in created.plan]
        LearnerTrainingPlanModule._base_manager.using(DB).filter(
            pk=stable_ids[1]
        ).update(position=5)

        preserved = reconcile_training_plan(self.learner.id, payload, authorization=self._auth())
        self.assertFalse(preserved.changed)
        self.assertEqual([row["position"] for row in preserved.plan], [1, 5])

        reordered = reconcile_training_plan(
            self.learner.id,
            payload,
            authorization=self._auth(),
            expected_version=preserved.plan_version,
            reorder=True,
        )
        self.assertEqual([row["position"] for row in reordered.plan], [1, 2])
        self.assertEqual([row["id"] for row in reordered.plan], stable_ids)
        repeated = reconcile_training_plan(
            self.learner.id,
            payload,
            authorization=self._auth(),
            expected_version=reordered.plan_version,
            reorder=True,
        )
        self.assertFalse(repeated.changed)
        self.assertEqual(repeated.plan_version, reordered.plan_version)

    def test_editor_patch_is_versioned_id_stable_and_projects_canonical_json(self):
        view = learning_plan_editor.canonical_learning_plan
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__

        def patch_plan(module_ids, version, *, account=None):
            request = RequestFactory().patch(
                f"/learner_api/learning-plan/{self.editor_source.pk}/",
                data=json.dumps({
                    "modules": [{"moduleId": module_id} for module_id in module_ids],
                    "expectedPlanVersion": version,
                }),
                content_type="application/json",
            )
            request.login_account = account or SimpleNamespace(role="staff")
            with patch(
                "learner_api.learning_plan._serialize",
                side_effect=lambda learner, canonical_plan, plan_version: {
                    "plan": list(canonical_plan), "planVersion": plan_version,
                },
            ), patch(
                "learner_api.learning_plan._invalidate_training_plan_caches"
            ) as invalidate, patch(
                "learner_api.subject_cache.bump_learners"
            ), patch(
                "learner_api.read_model_signals.enqueue_learner_home_refresh"
            ), patch(
                "config.cache_versions.bump"
            ):
                with self.captureOnCommitCallbacks(using=DB, execute=True):
                    response = view(request, self.editor_source.pk)
            return response, invalidate

        empty = training_plan_snapshot(self.editor_learner.pk, using=DB)
        self.assertEqual(empty.plan, ())
        self.assertEqual(empty.plan_version, empty_training_plan_version())

        first_response, first_invalidate = patch_plan([self.module_id], empty.plan_version)
        self.assertEqual(first_response.status_code, 200)
        first = training_plan_snapshot(self.editor_learner.pk, using=DB)
        first_component_week = next(
            week for week in first.plan[0]["weeks"] if week["components"]
        )
        first_ids = (
            first.plan[0]["id"],
            first_component_week["id"],
            first_component_week["components"][0]["id"],
        )
        first_invalidate.assert_called_once()

        response_plan = json.loads(first_response.content)['plan']
        self.assertEqual(response_plan[0]["moduleId"], self.module_id)
        self.assertNotIn("assignmentMode", response_plan[0])
        self.assertTrue(_payload_for(self.editor_learner.pk))
        self.assertEqual(response_plan, list(first.plan))

        repeated_response, _ = patch_plan([self.module_id], first.plan_version)
        self.assertEqual(repeated_response.status_code, 200)
        repeated = training_plan_snapshot(self.editor_learner.pk, using=DB)
        repeated_component_week = next(
            week for week in repeated.plan[0]["weeks"] if week["components"]
        )
        repeated_ids = (
            repeated.plan[0]["id"],
            repeated_component_week["id"],
            repeated_component_week["components"][0]["id"],
        )
        self.assertEqual(repeated_ids, first_ids)

        reordered_response, _ = patch_plan(
            [self.other_module_id, self.module_id], repeated.plan_version
        )
        self.assertEqual(reordered_response.status_code, 200)
        reordered = training_plan_snapshot(self.editor_learner.pk, using=DB)
        retained = next(row for row in reordered.plan if row["moduleId"] == self.module_id)
        self.assertEqual(retained["id"], first_ids[0])

        stale_response, stale_invalidate = patch_plan(
            [self.module_id], repeated.plan_version
        )
        self.assertEqual(stale_response.status_code, 409)
        stale_invalidate.assert_not_called()
        self.assertEqual(
            training_plan_snapshot(self.editor_learner.pk, using=DB).plan_version,
            reordered.plan_version,
        )

        empty_response, empty_invalidate = patch_plan([], reordered.plan_version)
        self.assertEqual(empty_response.status_code, 200)
        empty_invalidate.assert_called_once()
        emptied = training_plan_snapshot(self.editor_learner.pk, using=DB)
        self.assertEqual(emptied.plan, ())
        self.assertEqual(emptied.plan_version, empty_training_plan_version())

        denied_response, denied_invalidate = patch_plan(
            [self.module_id], reordered.plan_version,
            account=SimpleNamespace(role="learner", subject_id=self.editor_source.pk + 1),
        )
        self.assertEqual(denied_response.status_code, 403)
        denied_invalidate.assert_not_called()


class CanonicalTrainingPlanHistoryProtectionPostgresTests(TestCase):
    databases = {'default', DB}

    @classmethod
    def setUpClass(cls):
        _require_guarded_postgres()
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        if not settings.USE_DISPOSABLE_POSTGRES_TEST:
            return
        modules, _programmes, weeks, components = _seed_local_curriculum()
        learner = LearnerProfile._base_manager.using(DB).create(
            full_name='Historical Plan Test', email=f'history-{uuid.uuid4().hex}@example.invalid',
            phone_number='', lifecycle_status='active', learner_type='commercial', programme_status='')
        module = LearnerTrainingPlanModule._base_manager.using(DB).create(
            learner=learner, curriculum_module_id=modules[0], position=1)
        week = LearnerTrainingPlanWeek._base_manager.using(DB).create(
            plan_module=module, curriculum_week_id=weeks[0], position=1)
        # Saved historical placement predates the component's move to week two.
        component = LearnerTrainingPlanComponent._base_manager.using(DB).create(
            plan_week=week, curriculum_component_id=components[2], position=1)
        LearnerProgressEntry._base_manager.using(DB).create(
            learner=learner, plan_component=component, entry_order=0, kind='reading',
            module_ref=modules[0], week_ref=weeks[0], component_ref=components[2])

    def test_progress_dependency_blocks_cascade_and_keeps_link(self):
        # Choose the smallest linked plan so this safety proof remains focused
        # and does not transfer a very large learner plan over the test link.
        with connections[DB].cursor() as cursor:
            cursor.execute(
                '''
                with plan_sizes as (
                    select plan_module.learner_id, count(plan_component.id) as component_count
                    from "Learner".learner_training_plan_modules plan_module
                    left join "Learner".learner_training_plan_weeks plan_week
                      on plan_week.plan_module_id = plan_module.id
                    left join "Learner".learner_training_plan_components plan_component
                      on plan_component.plan_week_id = plan_week.id
                    group by plan_module.learner_id
                )
                select progress.id, progress.learner_id, progress.plan_component_id
                from "Learner".learner_progress_entries progress
                join plan_sizes on plan_sizes.learner_id = progress.learner_id
                where progress.plan_component_id is not null
                order by plan_sizes.component_count, progress.id
                limit 1
                '''
            )
            row = cursor.fetchone()
        linked = (
            {"id": row[0], "learner_id": row[1], "plan_component_id": row[2]}
            if row else None
        )
        self.assertIsNotNone(linked, "The isolated snapshot must retain linked historical progress.")
        payload = _payload_for(linked["learner_id"])
        target_component_id = (
            LearnerTrainingPlanComponent._base_manager.using(DB)
            .values_list("curriculum_component_id", flat=True)
            .get(pk=linked["plan_component_id"])
        )
        target_module_index = target_week_index = None
        for module_index, module in enumerate(payload):
            for week_index, week in enumerate(module["weeks"]):
                if any(item["componentId"] == target_component_id for item in week["components"]):
                    target_module_index = module_index
                    target_week_index = week_index
                    break
            if target_module_index is not None:
                break
        self.assertIsNotNone(target_module_index)

        direct = copy.deepcopy(payload)
        target_week = direct[target_module_index]["weeks"][target_week_index]
        target_week["components"] = [
            item for item in target_week["components"]
            if item["componentId"] != target_component_id
        ]
        parent_week = copy.deepcopy(payload)
        del parent_week[target_module_index]["weeks"][target_week_index]
        parent_module = copy.deepcopy(payload)
        del parent_module[target_module_index]

        for removal_kind, requested in (
            ("component", direct),
            ("week", parent_week),
            ("module", parent_module),
        ):
            with self.subTest(removal_kind=removal_kind):
                with self.assertRaises(TrainingPlanDependencyConflict) as caught:
                    reconcile_training_plan(
                        linked["learner_id"],
                        requested,
                        authorization=TrainingPlanAuthorization.for_staff(),
                    )
                self.assertEqual(caught.exception.code, "historical_progress_dependency")
                self.assertGreaterEqual(caught.exception.details["progressCount"], 1)
                self.assertTrue(
                    LearnerProgressEntry._base_manager.using(DB)
                    .filter(pk=linked["id"], plan_component_id=linked["plan_component_id"])
                    .exists()
                )
                self.assertTrue(
                    LearnerTrainingPlanComponent._base_manager.using(DB)
                    .filter(pk=linked["plan_component_id"])
                    .exists()
                )

    def test_existing_historical_placement_is_preserved_by_an_exact_save(self):
        with connections[DB].cursor() as cursor:
            cursor.execute(
                '''
                select plan_module.learner_id
                from "Learner".learner_training_plan_components plan_component
                join "Learner".learner_training_plan_weeks plan_week
                  on plan_week.id = plan_component.plan_week_id
                join "Learner".learner_training_plan_modules plan_module
                  on plan_module.id = plan_week.plan_module_id
                join curriculum.components component
                  on component.id = plan_component.curriculum_component_id
                where component.week_id is distinct from plan_week.curriculum_week_id
                group by plan_module.learner_id
                order by count(*), plan_module.learner_id
                limit 1
                '''
            )
            row = cursor.fetchone()
        self.assertIsNotNone(
            row, "The isolated Development snapshot must retain a historical placement."
        )
        learner_id = row[0]
        before = training_plan_snapshot(learner_id, using=DB)
        before_component_ids = {
            component["id"]
            for module in before.plan
            for week in module["weeks"]
            for component in week["components"]
        }

        result = reconcile_training_plan(
            learner_id,
            _payload_for(learner_id),
            authorization=TrainingPlanAuthorization.for_staff(),
            expected_version=before.plan_version,
            reorder=True,
            using=DB,
        )

        self.assertFalse(result.changed)
        after = training_plan_snapshot(learner_id, using=DB)
        after_component_ids = {
            component["id"]
            for module in after.plan
            for week in module["weeks"]
            for component in week["components"]
        }
        self.assertEqual(after.plan_version, before.plan_version)
        self.assertEqual(after_component_ids, before_component_ids)


class CanonicalTrainingPlanConcurrencyPostgresTests(unittest.TestCase):
    def test_two_writers_with_one_version_yield_one_success_and_one_stale_conflict(self):
        _require_guarded_postgres()
        if settings.USE_DISPOSABLE_POSTGRES_TEST:
            _seed_local_curriculum()

        module_ids = list(
            ModuleAuthoringModule.objects.using(DB)
            .values_list("module_catalogue_id", flat=True)[:2]
        )
        self.assertEqual(len(module_ids), 2)
        suffix = uuid.uuid4().hex
        learner = LearnerProfile._base_manager.using(DB).create(
            full_name="Phase One Concurrency Test",
            email=f"phase1-concurrency-{suffix}@example.invalid",
            phone_number="",
            lifecycle_status="active",
            learner_type="commercial",
            programme_status="",
        )
        try:
            initial = reconcile_training_plan(
                learner.id,
                [],
                authorization=TrainingPlanAuthorization.for_staff(),
            )
            barrier = threading.Barrier(2)
            outcomes = []
            outcome_lock = threading.Lock()

            def write(module_id):
                close_old_connections()
                try:
                    barrier.wait(timeout=10)
                    result = reconcile_training_plan(
                        learner.id,
                        [{"moduleId": module_id, "weeks": []}],
                        authorization=TrainingPlanAuthorization.for_staff(),
                        expected_version=initial.plan_version,
                    )
                    outcome = ("success", result.plan[0]["moduleId"])
                except TrainingPlanVersionConflict as exc:
                    outcome = ("stale", exc.code)
                except Exception as exc:  # surfaced by the outcome assertion below
                    outcome = ("error", type(exc).__name__)
                finally:
                    close_old_connections()
                with outcome_lock:
                    outcomes.append(outcome)

            threads = [threading.Thread(target=write, args=(module_id,)) for module_id in module_ids]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertCountEqual([item[0] for item in outcomes], ["success", "stale"])
            self.assertIn(_payload_for(learner.id)[0]["moduleId"], module_ids)
        finally:
            LearnerProfile._base_manager.using(DB).filter(pk=learner.id).delete()

