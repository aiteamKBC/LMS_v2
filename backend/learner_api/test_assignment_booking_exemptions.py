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
            cursor.executescript('''
                ATTACH DATABASE ':memory:' AS "Learner";
                ATTACH DATABASE ':memory:' AS enrolment;
                ATTACH DATABASE ':memory:' AS curriculum;
                CREATE TABLE enrolment."Created_users" (id INTEGER, "Learner_type" TEXT);
                CREATE TABLE "Learner".learners (id INTEGER, enrolment_id INTEGER, learner_type TEXT);
                CREATE TABLE "Learner".learner_training_plan_modules (learner_id INTEGER, module_ref TEXT);
                CREATE TABLE curriculum.components (id TEXT, type TEXT, module_catalogue_id TEXT, deleted_at TEXT);
                CREATE TABLE "Learner".assignment_booking_exemptions (enrolment_id INTEGER, component_id TEXT);
                INSERT INTO enrolment."Created_users" VALUES (1,'commercial'), (2,'commercial');
                INSERT INTO "Learner".learners VALUES (101,1,'commercial'), (102,2,'commercial');
                INSERT INTO "Learner".learner_training_plan_modules VALUES (101,'M'), (102,'M');
                INSERT INTO curriculum.components VALUES ('COMP-1','assignment','M',NULL),
                    ('COMP-2','assignment','M',NULL), ('MOVED','assignment','OTHER',NULL),
                    ('DELETED','assignment','M','2026-01-01');
                INSERT INTO "Learner".assignment_booking_exemptions VALUES (1,'COMP-1'),(1,'MOVED'),(1,'DELETED');
            ''')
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

    def test_unrelated_learner_component_or_kind_cannot_claim_a_grant(self):
        for fields in ({'learnerId': '2'}, {'learnerKind': 'apprenticeship'}, {'activityId': 'COMP-2'},
                       {'activityId': 'MOVED'}, {'activityId': 'DELETED'}, {'activityType': 'extra_activity'}):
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
