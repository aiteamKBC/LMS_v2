"""Old coach_api module names that now live in a context package.

`import coach_api.<old>` (and `from coach_api.<old> import x`,
`patch("coach_api.<old>.x")`) returns the new module itself, so the old and new
names are the same object and a patch on either reaches both.

To retire a name: repoint its callers to the new path, then delete its line.

Root files that stay on purpose:
- recordings_bunny, recordings_jobs, recordings_transcripts: the video worker hashes them by
  path (curriculum_api/recording_health.py SOURCE_FILES, .github/ci/video_worker_*.py), so a
  path change needs a release-timed CI change.
- run_recording_tests, run_unmatched_attendance_checks: test runners started with
  `python -m coach_api.<name>` (CI too); they move with the tests.
- Django entry points: admin, apps, models, urls, views (facade), views_compat.
"""
import importlib
import importlib.abc
import importlib.util
import sys

MOVED = {
    "activity_plan_events":            "coach_api.dashboard.domain.activity_plan_events",
    "activity_plan_reconcile":         "coach_api.dashboard.infrastructure.activity_plan_reconcile",
    "activity_plan_snapshots":         "coach_api.dashboard.infrastructure.activity_plan_snapshots",
    "activity_plan_stream":            "coach_api.dashboard.api.activity_plan_stream",
    "actual_session_resolution":       "coach_api.attendance.infrastructure.actual_session_resolution",
    "ai_marking":                      "coach_api.marking.api.ai_marking",
    "ai_reflection":                   "coach_api.marking.infrastructure.ai_reflection",
    "aptem_review_reconciliation":     "coach_api.reviews.infrastructure.aptem_review_reconciliation",
    "attendance_context":              "coach_api.attendance.api.attendance_context",
    "attendance_detail":               "coach_api.attendance.infrastructure.attendance_detail",
    "attendance_group":                "coach_api.attendance.infrastructure.attendance_group",
    "attendance_loading":              "coach_api.attendance.api.attendance_loading",
    "attendance_modules":              "coach_api.attendance.application.attendance_modules",
    "attendance_projection":           "coach_api.attendance.infrastructure.attendance_projection",
    "attendance_recent":               "coach_api.attendance.infrastructure.attendance_recent",
    "attendance_selected":             "coach_api.attendance.infrastructure.attendance_selected",
    "attendance_sessions":             "coach_api.attendance.infrastructure.attendance_sessions",
    "attendance_timing":               "coach_api.attendance.infrastructure.attendance_timing",
    "auth":                            "coach_api.shared.api.auth",
    "auto_review_reconciliation":      "coach_api.reviews.infrastructure.auto_review_reconciliation",
    "automatic_review_sessions":       "coach_api.reviews.application.automatic_review_sessions",
    "background_meeting_sync":         "coach_api.meetings.infrastructure.background_meeting_sync",
    "booking_availability":            "coach_api.calendar_booking.infrastructure.booking_availability",
    "booking_hours":                   "coach_api.calendar_booking.domain.booking_hours",
    "booking_reservations":            "coach_api.calendar_booking.domain.booking_reservations",
    "bound_actual_session":            "coach_api.attendance.infrastructure.bound_actual_session",
    "bulk_attendance":                 "coach_api.attendance.api.bulk_attendance",
    "bulk_register":                   "coach_api.attendance.infrastructure.bulk_register",
    "calendar_booking_only":           "coach_api.calendar_booking.application.calendar_booking_only",
    "calendar_identity":               "coach_api.calendar_booking.infrastructure.calendar_identity",
    "calendar_review_window":          "coach_api.reviews.infrastructure.calendar_review_window",
    "case_file":                       "coach_api.caseload.api.case_file",
    "case_file_payload_benchmark":     "coach_api.caseload.application.case_file_payload_benchmark",
    "case_file_reviews":               "coach_api.caseload.infrastructure.case_file_reviews",
    "case_file_reviews_benchmark":     "coach_api.caseload.application.case_file_reviews_benchmark",
    "caseload_placement":              "coach_api.caseload.infrastructure.caseload_placement",
    "completion_api":                  "coach_api.completion.api.completion_api",
    "completion_policy":               "coach_api.completion.application.completion_policy",
    "completion_reminders":            "coach_api.completion.domain.completion_reminders",
    "completion_source":               "coach_api.completion.infrastructure.completion_source",
    "completion_status":               "coach_api.completion.domain.completion_status",
    "csrf":                            "coach_api.shared.api.csrf",
    "dashboard_activity_plan":         "coach_api.dashboard.api.dashboard_activity_plan",
    "dashboard_cache":                 "coach_api.dashboard.infrastructure.dashboard_cache",
    "dashboard_refresh":               "coach_api.dashboard.infrastructure.dashboard_refresh",
    "dashboard_service":               "coach_api.dashboard.application.dashboard_service",
    "dashboard_signals":               "coach_api.dashboard.infrastructure.dashboard_signals",
    "dashboard_snapshot_scheduler":    "coach_api.dashboard.domain.dashboard_snapshot_scheduler",
    "dashboard_view":                  "coach_api.dashboard.api.dashboard_view",
    "directory_calendar":              "coach_api.calendar_booking.infrastructure.directory_calendar",
    "directory_projection":            "coach_api.directory.infrastructure.directory_projection",
    "directory_roster":                "coach_api.directory.application.directory_roster",
    "domain_identity":                 "coach_api.shared.infrastructure.domain_identity",
    "enrolment_documents":             "coach_api.caseload.api.enrolment_documents",
    "errors":                          "coach_api.shared.api.errors",
    "extra_activities":                "coach_api.caseload.api.extra_activities",
    "extra_activity_ai":               "coach_api.caseload.api.extra_activity_ai",
    "feedback_format":                 "coach_api.marking.domain.feedback_format",
    "graph_read_budget":               "coach_api.meetings.domain.graph_read_budget",
    "graph_transport":                 "coach_api.meetings.infrastructure.graph_transport",
    "identities":                      "coach_api.directory.infrastructure.identities",
    "imported_booking_state":          "coach_api.calendar_booking.application.imported_booking_state",
    "imported_meeting_inventory":      "coach_api.meetings.domain.imported_meeting_inventory",
    "imported_meeting_ownership":      "coach_api.meetings.infrastructure.imported_meeting_ownership",
    "imported_recording_archive":      "coach_api.recordings.infrastructure.imported_recording_archive",
    "imported_recording_playback":     "coach_api.recordings.api.imported_recording_playback",
    "imported_review_cancellation":    "coach_api.reviews.application.imported_review_cancellation",
    "imported_review_start":           "coach_api.reviews.infrastructure.imported_review_start",
    "ksb_review":                      "coach_api.reviews.api.ksb_review",
    "learner_review_prepare":          "coach_api.reviews.api.learner_review_prepare",
    "learning_plan_projection":        "coach_api.caseload.infrastructure.learning_plan_projection",
    "live_session_outcomes":           "coach_api.attendance.infrastructure.live_session_outcomes",
    "lms_support_tickets":             "coach_api.support.api.lms_support_tickets",
    "local_mcm_bookings":              "coach_api.calendar_booking.infrastructure.local_mcm_bookings",
    "marking_parts":                   "coach_api.marking.application.marking_parts",
    "mcm_monthly_log":                 "coach_api.monthly_activity.application.mcm_monthly_log",
    "meeting_outcomes":                "coach_api.meetings.infrastructure.meeting_outcomes",
    "meeting_reminders":               "coach_api.meetings.api.meeting_reminders",
    "meeting_summary_context":         "coach_api.meetings.api.meeting_summary_context",
    "migrated_completion":             "coach_api.completion.infrastructure.migrated_completion",
    "migrated_completion_views":       "coach_api.completion.api.migrated_completion_views",
    "migrated_initialization":         "coach_api.reviews.infrastructure.migrated_initialization",
    "migrated_intelligence_views":     "coach_api.reviews.api.migrated_intelligence_views",
    "migrated_monthly_log":            "coach_api.monthly_activity.infrastructure.migrated_monthly_log",
    "migrated_next_review_booking":    "coach_api.reviews.domain.migrated_next_review_booking",
    "migrated_otjh":                   "coach_api.reviews.infrastructure.migrated_otjh",
    "migrated_previous":               "coach_api.reviews.application.migrated_previous",
    "migrated_progress":               "coach_api.reviews.infrastructure.migrated_progress",
    "migrated_progress_pdf":           "coach_api.reviews.infrastructure.migrated_progress_pdf",
    "migrated_progress_views":         "coach_api.reviews.api.migrated_progress_views",
    "migrated_quality_summary":        "coach_api.reviews.api.migrated_quality_summary",
    "migrated_radar_carry_forward":    "coach_api.reviews.infrastructure.migrated_radar_carry_forward",
    "migrated_reopening":              "coach_api.reviews.infrastructure.migrated_reopening",
    "migrated_reopening_views":        "coach_api.reviews.api.migrated_reopening_views",
    "migrated_rescheduling":           "coach_api.reviews.api.migrated_rescheduling",
    "migrated_respondents":            "coach_api.reviews.application.migrated_respondents",
    "migrated_review_pdf":             "coach_api.reviews.api.migrated_review_pdf",
    "migrated_review_planning":        "coach_api.reviews.application.migrated_review_planning",
    "migrated_reviews":                "coach_api.reviews.domain.migrated_reviews",
    "migrated_session_scope":          "coach_api.reviews.infrastructure.migrated_session_scope",
    "migrated_signature_rules":        "coach_api.reviews.domain.migrated_signature_rules",
    "migrated_skills_radar":           "coach_api.reviews.infrastructure.migrated_skills_radar",
    "migrated_summary_attempts":       "coach_api.reviews.infrastructure.migrated_summary_attempts",
    "migrated_summary_binding":        "coach_api.reviews.infrastructure.migrated_summary_binding",
    "migrated_summary_errors":         "coach_api.reviews.application.migrated_summary_errors",
    "migrated_summary_generation":     "coach_api.reviews.infrastructure.migrated_summary_generation",
    "migrated_summary_upload":         "coach_api.reviews.api.migrated_summary_upload",
    "migrated_template_impact":        "coach_api.reviews.application.migrated_template_impact",
    "migrated_template_sync":          "coach_api.reviews.infrastructure.migrated_template_sync",
    "migrated_template_views":         "coach_api.reviews.api.migrated_template_views",
    "migrated_templates":              "coach_api.reviews.infrastructure.migrated_templates",
    "monthly_effectiveness_delivery":  "coach_api.monthly_activity.infrastructure.monthly_effectiveness_delivery",
    "monthly_effectiveness_render":    "coach_api.monthly_activity.infrastructure.monthly_effectiveness_render",
    "monthly_effectiveness_report":    "coach_api.monthly_activity.application.monthly_effectiveness_report",
    "monthly_effectiveness_scheduler": "coach_api.monthly_activity.infrastructure.monthly_effectiveness_scheduler",
    "monthly_focus":                   "coach_api.monthly_activity.infrastructure.monthly_focus",
    "monthly_logs":                    "coach_api.monthly_activity.api.monthly_logs",
    "native_mcm_otjh":                 "coach_api.monthly_activity.infrastructure.native_mcm_otjh",
    "otjh_ksb":                        "coach_api.caseload.infrastructure.otjh_ksb",
    "outlook_review_links":            "coach_api.reviews.api.outlook_review_links",
    "outlook_review_reconciliation":   "coach_api.reviews.infrastructure.outlook_review_reconciliation",
    "overview_modules":                "coach_api.dashboard.infrastructure.overview_modules",
    "personal_learning":               "coach_api.caseload.api.personal_learning",
    "personal_support_access":         "coach_api.support.api.personal_support_access",
    "personal_support_booking":        "coach_api.support.api.personal_support_booking",
    "personal_support_form":           "coach_api.support.infrastructure.personal_support_form",
    "presentations":                   "coach_api.marking.api.presentations",
    "previous_review_transcript_pdf":  "coach_api.reviews.api.previous_review_transcript_pdf",
    "progress_review_completion":      "coach_api.completion.application.progress_review_completion",
    "quality_feedback_catalog":        "coach_api.quality.domain.quality_feedback_catalog",
    "quality_form_api":                "coach_api.quality.api.quality_form_api",
    "quality_form_definition":         "coach_api.quality.domain.quality_form_definition",
    "quality_review_api":              "coach_api.quality.api.quality_review_api",
    "quality_review_pdf":              "coach_api.quality.infrastructure.quality_review_pdf",
    "quality_review_pdf_layout":       "coach_api.quality.infrastructure.quality_review_pdf_layout",
    "quality_review_store":            "coach_api.quality.infrastructure.quality_review_store",
    "quality_review_template":         "coach_api.quality.domain.quality_review_template",
    "quality_review_tickets":          "coach_api.quality.api.quality_review_tickets",
    "quality_review_types":            "coach_api.quality.domain.quality_review_types",
    "read_model":                      "coach_api.dashboard.infrastructure.read_model",
    "reconciliation_links":            "coach_api.reviews.infrastructure.reconciliation_links",
    "reconciliation_schema":           "coach_api.reviews.infrastructure.reconciliation_schema",
    "recording_archive":               "coach_api.recordings.infrastructure.recording_archive",
    "recordings_api":                  "coach_api.recordings.api.recordings_api",
    "recordings_cache":                "coach_api.recordings.infrastructure.recordings_cache",
    "recordings_calendar":             "coach_api.recordings.application.recordings_calendar",
    "recordings_calendar_media":       "coach_api.recordings.infrastructure.recordings_calendar_media",
    "recordings_calendar_sync":        "coach_api.recordings.application.recordings_calendar_sync",
    "recordings_categories":           "coach_api.recordings.infrastructure.recordings_categories",
    "recordings_errors":               "coach_api.recordings.domain.recordings_errors",
    "recordings_evidence":             "coach_api.recordings.infrastructure.recordings_evidence",
    "recordings_index":                "coach_api.recordings.infrastructure.recordings_index",
    "recordings_keywords":             "coach_api.recordings.domain.recordings_keywords",
    "recordings_link_api":             "coach_api.recordings.api.recordings_link_api",
    "recordings_links":                "coach_api.recordings.infrastructure.recordings_links",
    "recordings_media":                "coach_api.recordings.infrastructure.recordings_media",
    "recordings_parts":                "coach_api.recordings.application.recordings_parts",
    "recordings_pdf":                  "coach_api.recordings.infrastructure.recordings_pdf",
    "recordings_quality":              "coach_api.recordings.infrastructure.recordings_quality",
    "recordings_quality_api":          "coach_api.recordings.api.recordings_quality_api",
    "recordings_response_cache":       "coach_api.recordings.infrastructure.recordings_response_cache",
    "recordings_retained":             "coach_api.recordings.infrastructure.recordings_retained",
    "recordings_saved_evidence":       "coach_api.recordings.infrastructure.recordings_saved_evidence",
    "recordings_transport":            "coach_api.recordings.api.recordings_transport",
    "review_attendance_display":       "coach_api.reviews.infrastructure.review_attendance_display",
    "review_attendance_links":         "coach_api.reviews.api.review_attendance_links",
    "review_attendance_policy":        "coach_api.reviews.domain.review_attendance_policy",
    "review_captions":                 "coach_api.reviews.application.review_captions",
    "review_categories":               "coach_api.reviews.application.review_categories",
    "review_events":                   "coach_api.reviews.infrastructure.review_events",
    "review_followup":                 "coach_api.reviews.application.review_followup",
    "review_handover":                 "coach_api.reviews.infrastructure.review_handover",
    "review_pdf":                      "coach_api.reviews.api.review_pdf",
    "review_quality_transcripts":      "coach_api.reviews.infrastructure.review_quality_transcripts",
    "review_reconciliation":           "coach_api.reviews.infrastructure.review_reconciliation",
    "review_reschedule_evidence":      "coach_api.reviews.application.review_reschedule_evidence",
    "review_rescheduling":             "coach_api.reviews.infrastructure.review_rescheduling",
    "review_sources":                  "coach_api.reviews.infrastructure.review_sources",
    "review_transcript_pdf":           "coach_api.reviews.api.review_transcript_pdf",
    "support_tickets":                 "coach_api.support.api.support_tickets",
    "unmatched_attendance":            "coach_api.attendance.api.unmatched_attendance",
    "unmatched_notifications":         "coach_api.attendance.infrastructure.unmatched_notifications",
    "unmatched_sessions":              "coach_api.attendance.application.unmatched_sessions",
    "validation":                      "coach_api.shared.api.validation",
    "weekly_contract":                 "coach_api.caseload.domain.weekly_contract",
    "weekly_learning":                 "coach_api.caseload.infrastructure.weekly_learning",
    "weekly_live_attendance":          "coach_api.attendance.application.weekly_live_attendance",
    "withdrawn_visibility":            "coach_api.caseload.domain.withdrawn_visibility",
}

# Layer modules carved out of a moved module above, not out of views.py. Like the
# module they came from, they keep their own bindings: views neither re-exports
# their names nor forwards patches to them.
MOVED_SPLITS = frozenset({
    "coach_api.reviews.application.outlook_review_linking",   # from reviews.api.outlook_review_links
    "coach_api.reviews.domain.outlook_occurrence",            # from reviews.api.outlook_review_links
    "coach_api.reviews.infrastructure.outlook_occurrences",   # from reviews.api.outlook_review_links
    "coach_api.support.domain.personal_support_plan",         # from support.api.personal_support_booking
    "coach_api.attendance.application.attendance_version",    # from attendance.api.bulk_attendance
    "coach_api.meetings.application.meeting_summary_context", # from meetings.api.meeting_summary_context
    "coach_api.reviews.infrastructure.migrated_review_render", # from reviews.api.migrated_review_pdf
    "coach_api.quality.application.effectiveness",            # from quality.api.quality_review_api
    "coach_api.dashboard.application.activity_plan_counts",   # from dashboard.api.dashboard_activity_plan
    "coach_api.reviews.application.reschedule_eligibility",   # from reviews.api.migrated_rescheduling
    "coach_api.reviews.domain.attendance_projection",         # from reviews.api.review_attendance_links
    "coach_api.attendance.infrastructure.delivery_occurrences", # from attendance.api.bulk_attendance
    "coach_api.recordings.infrastructure.coach_directory",    # from recordings.api.recordings_api
    "coach_api.completion.infrastructure.calendar_mirror",    # from completion.api.migrated_completion_views
    "coach_api.support.application.support_booking",          # from support.api.personal_support_booking
    "coach_api.reviews.infrastructure.previous_review_sources", # from reviews.application.migrated_previous
    "coach_api.reviews.infrastructure.attendance_link_reads",  # from reviews.api.review_attendance_links
    "coach_api.reviews.application.review_resources",          # from reviews.api.migrated_intelligence_views
    "coach_api.reviews.infrastructure.review_graph_resources", # from reviews.api.migrated_intelligence_views
    "coach_api.ai_feedback.domain.draft_values",               # from marking.api.ai_marking
    "coach_api.ai_feedback.domain.evidence_text",              # from marking.api.ai_marking
    "coach_api.ai_feedback.domain.prompt_text",                # from marking.api.ai_marking
    "coach_api.ai_feedback.infrastructure.evidence_files",     # from marking.api.ai_marking
    "coach_api.ai_feedback.infrastructure.ksb_sources",        # from marking.api.ai_marking
    "coach_api.ai_feedback.infrastructure.policy_files",       # from marking.api.ai_marking
    "coach_api.ai_feedback.infrastructure.learner_context",    # from marking.api.ai_marking
    "coach_api.ai_feedback.infrastructure.openai_calls",       # from marking.api.ai_marking
    "coach_api.ai_feedback.application.feedback_drafts",       # from marking.api.ai_marking
    "coach_api.ai_feedback.api.submission_scope",              # from marking.api.ai_marking
    "coach_api.ai_feedback.api.draft_views",                   # from marking.api.ai_marking
    "coach_api.recording_storage.domain.blob_names",           # from recordings.infrastructure.recording_archive
    "coach_api.recording_storage.infrastructure.archive_settings", # from recordings.infrastructure.recording_archive
    "coach_api.recording_storage.infrastructure.coach_recordings", # from recordings.infrastructure.recording_archive
    "coach_api.recording_storage.infrastructure.coach_transcripts", # from recordings.infrastructure.recording_archive
    "coach_api.recording_storage.infrastructure.live_session_archive", # from recordings.infrastructure.recording_archive
    "coach_api.case_file_sections.api.section_projections",   # from caseload.api.case_file
    "coach_api.case_file_sections.api.case_file_context",     # from caseload.api.case_file
    "coach_api.case_file_sections.application.plan_tabs",     # from caseload.api.case_file
    "coach_api.case_file_sections.api.overview",              # from caseload.api.case_file
    "coach_api.case_file_sections.api.header_summary",        # from caseload.api.case_file
    "coach_api.recording_sessions.infrastructure.roster_reads", # from recordings.api.recordings_api
    "coach_api.recording_sessions.api.transport",             # from recordings.api.recordings_api
    "coach_api.recording_sessions.api.roster_views",          # from recordings.api.recordings_api
    "coach_api.recording_sessions.api.calendar_views",        # from recordings.api.recordings_api
    "coach_api.recording_sessions.api.session_access",        # from recordings.api.recordings_api
    "coach_api.recording_sessions.api.session_views",         # from recordings.api.recordings_api
    "coach_api.recording_sessions.api.evidence_views",        # from recordings.api.recordings_api
    "coach_api.review_intelligence.api.review_association",   # from reviews.api.migrated_intelligence_views
    "coach_api.review_intelligence.api.intelligence_payload", # from reviews.api.migrated_intelligence_views
    "coach_api.review_intelligence.application.session_evidence", # from reviews.api.migrated_intelligence_views
    "coach_api.review_intelligence.api.check_session_views",  # from reviews.api.migrated_intelligence_views
    "coach_api.review_intelligence.api.intelligence_views",   # from reviews.api.migrated_intelligence_views
    "coach_api.aptem_reconciliation.application.reconciliation_codes", # from reviews.infrastructure.aptem_review_reconciliation
    "coach_api.aptem_reconciliation.application.history_links", # from reviews.infrastructure.aptem_review_reconciliation
    "coach_api.aptem_reconciliation.application.booking_rows", # from reviews.infrastructure.aptem_review_reconciliation
    "coach_api.aptem_reconciliation.application.review_classification", # from reviews.infrastructure.aptem_review_reconciliation
    "coach_api.aptem_reconciliation.infrastructure.reconciliation_preview", # from reviews.infrastructure.aptem_review_reconciliation
})


class _AliasLoader(importlib.abc.Loader):
    # The import system publishes whatever create_module returns in sys.modules
    # before exec_module runs, and a thread importing the old name at that
    # moment receives that very object. Returning the real module (instead of
    # an empty placeholder swapped out later) gives every thread the same,
    # fully imported module.
    def create_module(self, spec):
        module = importlib.import_module(MOVED[spec.name.rpartition(".")[2]])
        spec.loader_state = module.__spec__
        return module

    def exec_module(self, module):
        # The import system stamps the alias spec onto the module it was
        # given; hand the real module its own spec back (relative imports,
        # reload and tooling read it).
        module.__spec__ = module.__spec__.loader_state


class _MovedFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        package, _, name = fullname.rpartition(".")
        if package == "coach_api" and name in MOVED:
            return importlib.util.spec_from_loader(fullname, _AliasLoader())
        return None


def install():
    if not any(isinstance(f, _MovedFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _MovedFinder())
