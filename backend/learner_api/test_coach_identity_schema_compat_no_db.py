from django.test import SimpleTestCase

from coach_api.models import CoachAbsenceReport


class CanonicalCoachIdentityReadTests(SimpleTestCase):
    """Learner reads must not name copied Coach identity columns after SM-14."""

    removed_identity_columns = (
        'owner_email', 'owner_name', 'learner_name', 'learner_email',
    )

    def assert_canonical_projection(self, queryset):
        sql = str(queryset.query).lower()
        for column in self.removed_identity_columns:
            self.assertNotIn(f'coach_absence_report"."{column}', sql)

    def test_meeting_attendance_projection_clears_legacy_default_ordering(self):
        query = (
            CoachAbsenceReport.objects.filter(enrolment_id=125)
            .order_by()
            .values_list('attendance_id', flat=True)
        )
        self.assert_canonical_projection(query)
        self.assertFalse(query.query.default_ordering)

    def test_calendar_recovery_projection_selects_only_canonical_fields(self):
        query = (
            CoachAbsenceReport.objects.filter(
                enrolment_id=125,
                status=CoachAbsenceReport.STATUS_APPROVED,
                recovery_method='alternative',
            )
            .only('id', 'catchup_event_key', 'session_title', 'session_date')
            .order_by('-session_date', 'id')
        )
        self.assert_canonical_projection(query)

    def test_link_projection_does_not_inherit_learner_name_ordering(self):
        query = (
            CoachAbsenceReport.objects.filter(catchup_event_key__in=['catch-up:1'])
            .exclude(status=CoachAbsenceReport.STATUS_DECLINED)
            .order_by()
            .values_list('catchup_event_key', 'id')
        )
        self.assert_canonical_projection(query)
        self.assertFalse(query.query.default_ordering)

    def test_full_report_projects_identity_from_canonical_foreign_keys(self):
        query = CoachAbsenceReport.objects.filter(
            owner_email__iexact='coach@example.test', enrolment_id=125,
        )
        sql = str(query.query).lower()
        self.assert_canonical_projection(query)
        self.assertIn('coach_absence_report"."coach_id', sql)
        self.assertIn('coach_absence_report"."learner_id', sql)
        self.assertIn('curriculum"."coaches', sql)
        self.assertIn('learner"."learners', sql)
