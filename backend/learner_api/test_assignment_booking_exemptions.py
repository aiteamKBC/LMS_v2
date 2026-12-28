"""Exercise the grant lookup against private tables and the normal 13 checks."""
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from django.db.utils import ConnectionHandler

from . import monthly_assignment as assignments
from . import tests_monthly_assignment as fixtures


class AssignmentBookingExemptionTests(TestCase):
    def setUp(self):
        db = ConnectionHandler({"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}})["default"]
        self.addCleanup(db.close)
        self.enterContext(patch.object(assignments, "connections", {"enrolment": db}))
        with db.cursor() as cursor:
            db.connection.create_function("btrim", 1, str.strip)
            cursor.executescript('''
                ATTACH DATABASE ':memory:' AS "Learner";
                ATTACH DATABASE ':memory:' AS enrolment;
                ATTACH DATABASE ':memory:' AS curriculum;
                CREATE TABLE enrolment."Created_users" (id INTEGER, "Learner_type" TEXT);
                CREATE TABLE "Learner".learners (id INTEGER, enrolment_id INTEGER, learner_type TEXT);
                CREATE TABLE "Learner".learner_training_plan_modules (id INTEGER, learner_id INTEGER, curriculum_module_id TEXT, retired_at TEXT);
                CREATE TABLE "Learner".learner_training_plan_weeks (id INTEGER, plan_module_id INTEGER, curriculum_week_id TEXT);
                CREATE TABLE "Learner".learner_training_plan_components (plan_week_id INTEGER, curriculum_component_id TEXT);
                CREATE TABLE curriculum.modules (module_catalogue_id TEXT,status TEXT);
                CREATE TABLE curriculum.weeks (id TEXT,module_catalogue_id TEXT,status TEXT);
                CREATE TABLE curriculum.components (id TEXT, type TEXT, module_catalogue_id TEXT, status TEXT, week_id TEXT);
                CREATE TABLE "Learner".assignment_booking_exemptions (enrolment_id INTEGER, component_id TEXT);
                INSERT INTO enrolment."Created_users" VALUES (1,'commercial'), (2,'commercial');
                INSERT INTO "Learner".learners VALUES (101,1,'commercial'), (102,2,'commercial');
                INSERT INTO "Learner".learner_training_plan_modules VALUES (10,101,'M',NULL), (20,102,'M',NULL);
                INSERT INTO "Learner".learner_training_plan_weeks VALUES (11,10,'W'), (21,20,'W');
                INSERT INTO "Learner".learner_training_plan_components VALUES (11,'COMP-1'),(21,'COMP-1'),(11,'COMP-2'),
                    (11,'MOVED'),(11,'DELETED'),(11,'OTHER-WEEK');
                INSERT INTO curriculum.modules VALUES ('M','active');
                INSERT INTO curriculum.weeks VALUES ('W','M','active'), ('W2','M','active');
                INSERT INTO curriculum.components VALUES ('COMP-1','assignment','M',NULL,'W'),
                    ('COMP-2','assignment','M',NULL,'W'), ('MOVED','assignment','OTHER',NULL,'W'),
                    ('DELETED','assignment','M','inactive','W'), ('OTHER-WEEK','assignment','M','active','W2');
                INSERT INTO "Learner".assignment_booking_exemptions VALUES (1,'COMP-1'),(1,'MOVED'),(1,'DELETED'),(1,'OTHER-WEEK');
            ''')
            cursor.execute('ALTER TABLE "Learner".learner_training_plan_components ADD COLUMN retired_at TEXT')
        self.payload = fixtures.MonthlyAssignmentTests().payload()
        self.payload['monthlyAssignment']['meetingKey'] = ''

    def checks(self, **fields):
        with patch.object(assignments, 'resubmission_booking_satisfied', return_value=False):
            checks = assignments.assignment_checks({**self.payload, **fields}, evidence_ids={'file-1'},
                                                    allowed_ksbs={'K1'}, claimed_hours={})
        return {check['key']: check for check in checks}

    def test_only_booking_is_waived_and_no_meeting_is_created(self):
        with patch.object(assignments, 'coaching_meeting_booked') as booked:
            checks = self.checks()
            booked.assert_not_called()
        self.assertEqual(len(checks), 13)
        self.assertTrue(all(c['passed'] for c in checks.values()))
        self.assertTrue(checks['meeting']['exempt'])
        self.assertEqual(self.payload['monthlyAssignment']['meetingKey'], '')
        self.assertFalse(self.checks(assignmentAnswer='')['answer']['passed'])
        self.payload['monthlyAssignment']['presentationReviewed'] = False
        self.assertFalse(self.checks()['presentation']['passed'])
        self.payload['monthlyAssignment']['month'] = ''
        self.assertFalse(self.checks()['meeting']['passed'])

    def test_a_retired_module_cannot_confer_an_exemption(self):
        with assignments.connections["enrolment"].cursor() as cursor:
            cursor.execute("""UPDATE "Learner".learner_training_plan_modules SET retired_at='2026-01-01'""")
        self.assertFalse(self.checks()['meeting']['passed'])

    def test_a_retired_assignment_cannot_confer_an_exemption(self):
        with assignments.connections['enrolment'].cursor() as cursor:
            cursor.execute('UPDATE "Learner".learner_training_plan_components SET retired_at=%s WHERE plan_week_id=11 AND curriculum_component_id=%s', ['2026-12-26', 'COMP-1'])
        self.assertFalse(self.checks()['meeting']['passed'])

    def test_unrelated_learner_component_or_kind_cannot_claim_a_grant(self):
        for fields in ({'learnerId': '2'}, {'learnerKind': 'apprenticeship'}, {'activityId': 'COMP-2'},
                       {'activityId': 'OTHER-WEEK'}, {'activityId': 'MOVED'}, {'activityId': 'DELETED'}, {'activityType': 'extra_activity'}):
            with self.subTest(**fields):
                check = self.checks(**fields, activityTitle='TARP 01', bookingExempt=True)['meeting']
                self.assertFalse(check['passed'])
                self.assertNotIn('exempt', check)

    def test_completion_rechecks_grant_and_preserves_presentation_and_progress(self):
        db = MagicMock()
        cursor = db.cursor.return_value.__enter__.return_value
        draft = ('draft-id', 'draft', self.payload, None, None, None, None)
        save = MagicMock()
        self.enterContext(patch.object(assignments, 'connections', {'enrolment': db}))
        self.enterContext(patch.object(assignments.transaction, 'atomic'))
        self.enterContext(patch.object(assignments, 'approved_evidence_ids', return_value={'file-1'}))
        self.enterContext(patch.object(assignments, 'available_ksb_codes', return_value={'K1'}))
        self.enterContext(patch('learner_api.reflection_submissions._reflection_lineage',
                                return_value={'progress_entry_id': 'progress'}))

        # Each submission checks the locked draft, prior booking and current grant.
        cursor.fetchone.side_effect = [draft, None, None]
        with self.assertRaisesRegex(ValueError, 'requirements changed'):
            assignments.complete_saved_assignment('commercial', '1', 'COMP-1', {}, save)
        save.assert_not_called()
        cursor.fetchone.side_effect = [draft, None, (1,)]
        record = {}
        assignments.complete_saved_assignment('commercial', '1', 'COMP-1', record, save)
        save.assert_called_once()
        self.assertEqual(record['ksbs'], ['K1'])
        stored = json.loads(cursor.execute.call_args.args[1][0])
        self.assertEqual(stored['monthlyAssignment']['meetingKey'], '')
        self.assertTrue(stored['monthlyAssignment']['presentationReviewed'])
        self.assertTrue(next(c for c in stored['qualityChecks'] if c['key'] == 'meeting')['exempt'])

    def test_previous_exemption_does_not_count_as_a_verified_rebooking(self):
        db = MagicMock()
        check = self.checks()['meeting']
        stored = {'monthlyAssignment': {'month': '2026-09', 'meetingKey': 'unverified'}, 'qualityChecks': [check]}
        db.cursor.return_value.__enter__.return_value.fetchone.return_value = ('rejected', stored)
        with patch.object(assignments, 'connections', {'enrolment': db}):
            self.assertFalse(assignments.resubmission_booking_satisfied(self.payload))
