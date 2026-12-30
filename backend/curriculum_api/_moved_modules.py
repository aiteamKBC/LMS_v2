"""Old curriculum_api module names that now live in a context package.

`import curriculum_api.<old>` (and `from curriculum_api.<old> import x`,
`patch("curriculum_api.<old>.x")`) returns the new module itself, so the old
and new names are the same object and a patch on either reaches both.

To retire a name: repoint its callers to the new path, then delete its line.
Shims that still exist as files in the root are kept on purpose; see
ROOT_FILES.md for why each one cannot become a line here.
"""
import importlib
import importlib.abc
import importlib.util
import sys

MOVED = {
    "activity":                      "curriculum_api.catalogue.infrastructure.activity",
    "attendance_link_store":         "curriculum_api.attendance.infrastructure.attendance_link_store",
    "bulk_attendance_kbc_history":   "curriculum_api.attendance.api.bulk_attendance_kbc_history",
    "bulk_attendance_learners":      "curriculum_api.attendance.api.bulk_attendance_learners",
    "bulk_attendance_live_day":      "curriculum_api.attendance.api.bulk_attendance_live_day",
    "bulk_attendance_live_register": "curriculum_api.attendance.infrastructure.bulk_attendance_live_register",
    "bunny_module_collections":      "curriculum_api.meetings.infrastructure.bunny_module_collections",
    "calendar_endpoints":            "curriculum_api.catalogue.api.calendar_endpoints",
    "canonical_read_sql":            "curriculum_api.catalogue.infrastructure.canonical_read_sql",
    "caption_tracks":                "curriculum_api.meetings.domain.caption_tracks",
    "cohort_rename":                 "curriculum_api.catalogue.infrastructure.cohort_rename",
    "component_schedule":            "curriculum_api.catalogue.domain.component_schedule",
    "content_cache":                 "curriculum_api.catalogue.infrastructure.content_cache",
    "country_calendar_scheduler":    "curriculum_api.catalogue.infrastructure.country_calendar_scheduler",
    "course_pricing":                "curriculum_api.catalogue.domain.course_pricing",
    "england_holidays":              "curriculum_api.catalogue.application.england_holidays",
    "group_coaches":                 "curriculum_api.catalogue.infrastructure.group_coaches",
    "holiday_invitation_notice":     "curriculum_api.catalogue.application.holiday_invitation_notice",
    "http_cache":                    "curriculum_api.catalogue.api.http_cache",
    "integrity_urls":                "curriculum_api.meetings.api.integrity_urls",
    "ksb_achievement":               "curriculum_api.catalogue.domain.ksb_achievement",
    "learner_activity_attendance":   "curriculum_api.attendance.infrastructure.learner_activity_attendance",
    "learner_activity_status":       "curriculum_api.reporting.api.learner_activity_status",
    "learner_impact_summary":        "curriculum_api.reporting.domain.learner_impact_summary",
    "learner_ksb_sync":              "curriculum_api.catalogue.application.learner_ksb_sync",
    "lecture_events":                "curriculum_api.meetings.infrastructure.lecture_events",
    "lecture_notifications":         "curriculum_api.meetings.infrastructure.lecture_notifications",
    "lecture_subscriptions":         "curriculum_api.meetings.infrastructure.lecture_subscriptions",
    "legacy_free_course_adoption":   "curriculum_api.catalogue.application.legacy_free_course_adoption",
    "legacy_free_course_migration":  "curriculum_api.catalogue.domain.legacy_free_course_migration",
    "linked_recording_access":       "curriculum_api.meetings.infrastructure.linked_recording_access",
    "live_holiday_policy":           "curriculum_api.catalogue.application.live_holiday_policy",
    "live_session_absences":         "curriculum_api.attendance.infrastructure.live_session_absences",
    "mcm_planning":                  "curriculum_api.review_management.domain.mcm_planning",
    "meeting_summary_fields":        "curriculum_api.meetings.domain.meeting_summary_fields",
    "meeting_summary_repair":        "curriculum_api.meetings.infrastructure.meeting_summary_repair",
    "module_collaboration":          "curriculum_api.catalogue.api.module_collaboration",
    "module_collaboration_consumer": "curriculum_api.catalogue.api.module_collaboration_consumer",
    "module_hours_schema":           "curriculum_api.catalogue.infrastructure.module_hours_schema",
    "module_hours_workflows":        "curriculum_api.catalogue.api.module_hours_workflows",
    "openapi_docs":                  "curriculum_api.catalogue.api.openapi_docs",
    "parallel_attendance_register":  "curriculum_api.attendance.application.parallel_attendance_register",
    "placement_rename":              "curriculum_api.catalogue.infrastructure.placement_rename",
    "programme_ksb_stats_batch":     "curriculum_api.reporting.api.programme_ksb_stats_batch",
    "programme_name_sql":            "curriculum_api.catalogue.infrastructure.programme_name_sql",
    "progress_errors":               "curriculum_api.reporting.domain.progress_errors",
    "qr_attendance_urls":            "curriculum_api.attendance.api.qr_attendance_urls",
    "record_snapshots":              "curriculum_api.catalogue.api.record_snapshots",
    "recording_views":               "curriculum_api.meetings.api.recording_views",
    "recordings_calendar":           "curriculum_api.meetings.api.recordings_calendar",
    "recordings_calendar_policy":    "curriculum_api.meetings.domain.recordings_calendar_policy",
    "recordings_external":           "curriculum_api.meetings.api.recordings_external",
    "recordings_external_policy":    "curriculum_api.meetings.domain.recordings_external_policy",
    "recordings_library":            "curriculum_api.meetings.api.recordings_library",
    "review_display":                "curriculum_api.review_management.domain.review_display",
    "session_artifact_placement":    "curriculum_api.meetings.domain.session_artifact_placement",
    "session_bunny_policy":          "curriculum_api.meetings.infrastructure.session_bunny_policy",
    "session_component_identity":    "curriculum_api.meetings.infrastructure.session_component_identity",
    "session_graph":                 "curriculum_api.meetings.domain.session_graph",
    "session_recording_review":      "curriculum_api.meetings.infrastructure.session_recording_review",
    "session_sync_runtime":          "curriculum_api.meetings.infrastructure.session_sync_runtime",
    "session_transcripts":           "curriculum_api.meetings.domain.session_transcripts",
    "shared_build":                  "curriculum_api.catalogue.infrastructure.shared_build",
    "shared_recordings":             "curriculum_api.meetings.infrastructure.shared_recordings",
    "source_activity_ksbs":          "curriculum_api.catalogue.infrastructure.source_activity_ksbs",
    "study_weeks":                   "curriculum_api.catalogue.domain.study_weeks",
    "teaching_quality":              "curriculum_api.catalogue.api.teaching_quality",
    "template_ksbs":                 "curriculum_api.catalogue.infrastructure.template_ksbs",
    "transcript_transport":          "curriculum_api.meetings.infrastructure.transcript_transport",
    "tutor_notification_schema":     "curriculum_api.directory.infrastructure.tutor_notification_schema",
    "tutor_notifications":           "curriculum_api.catalogue.api.tutor_notifications",
    "upload_storage":                "curriculum_api.catalogue.infrastructure.upload_storage",
    "video_sources":                 "curriculum_api.catalogue.infrastructure.video_sources",
    "web_week_points":               "curriculum_api.catalogue.api.web_week_points",
    "web_week_points_schema":        "curriculum_api.catalogue.infrastructure.web_week_points_schema",
    "week_plan_alignment":           "curriculum_api.catalogue.domain.week_plan_alignment",
    "week_visibility":               "curriculum_api.catalogue.infrastructure.week_visibility",
    "write_shape":                   "curriculum_api.catalogue.domain.write_shape",
}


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
        if package == "curriculum_api" and name in MOVED:
            return importlib.util.spec_from_loader(fullname, _AliasLoader())
        return None


def install():
    if not any(isinstance(f, _MovedFinder) for f in sys.meta_path):
        sys.meta_path.insert(0, _MovedFinder())
