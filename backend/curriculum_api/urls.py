from django.urls import path
from .video_imports import component_video, tracked_save
from coach_api import migrated_template_views

from system_audit import activity as system_activity

from .catalogue.api import calendar_endpoints
from . import learner_assignments, programme_audit, quality, views
from .catalogue.infrastructure import activity
from .review_management.api import schedule as review_schedule, types as review_types, templates as reviews
from .catalogue.api.archive_index import curriculum_archive_index
from .reporting.api.programme_ksb_stats_batch import curriculum_programmes_ksb_stats
from .catalogue.api.record_snapshots import curriculum_record_snapshot
from curriculum_api.catalogue.api.free_course_conversion import convert_free_course
from curriculum_api.catalogue.api import free_course_authoring as free_course_authoring
from .catalogue.api.module_live import curriculum_live, curriculum_module_changes
from .catalogue.api.module_collaboration import collaboration_configuration
from .catalogue.api.module_uploads import module_uploaded_files
from .meetings.api.session_attachments import upload_attachment
from .catalogue.api.web_week_points import week_points
from .catalogue.api.studio_week_points import studio_week_points
from . import learner_directory
from . import learner_directory_details
from .teams_attendee_compare import teams_meeting_attendee_comparison
from .teams_permission_check import teams_meeting_permission_check
from .teams_imported_participants import imported_meeting_participants
from .teams_imported_calendar_update import imported_calendar_update
from .teams_imported_calendar_auth import imported_calendar_connect, imported_calendar_connection
from .teams_dial_in import teams_meeting_dial_in
from .teams_options_retry import teams_meeting_options_retry
from .teams_endpoint_guard import teams_staff_required
from .teams_existing_series import existing_series
from .teams_create_guard import teams_create_status, teams_meeting_collection
from .teams_create_drafts import teams_create_draft
from .teams_schedule_delivery import forward_schedule_email, schedule_email
from .teams_calendar_state import sync_calendar_state
from .teams_people_refresh import teams_people_refresh
from .teams_directory import search_teams_directory
from .bulk_attendance_learners import bulk_attendance_learners
from .attendance.api.bulk_attendance_cohorts import bulk_attendance_cohorts
from .attendance.api.history import (
    bulk_attendance_kbc_history,
    bulk_attendance_kbc_recent,
    bulk_attendance_day_learners,
    bulk_attendance_kbc_month_records,
)
from .bulk_attendance_kbc_history import bulk_attendance_save_attendance, bulk_attendance_delete_attendance
from .attendance.api.bulk_attendance_live_day import bulk_attendance_live_day
from .attendance.api.live_register import bulk_attendance_live_day_records, bulk_attendance_live_month_records
from .teams_calendar_actions import calendar_action
from .teams_week_meeting import (
    curriculum_live_session_meeting_scope,
    curriculum_week_teams_meeting,
    curriculum_week_teams_meeting_detail,
)
from . import session_results
from .catalogue.api import tutor_notifications
from .meetings.api import recordings_external
from .meetings.api import recordings_library
from .meetings.api import recordings_calendar
from .meetings.api import recordings_day
from .attendance.api.attendance_corrections import session_attendance_correction
from .reporting.api.learner_activity_status import activity_status
from .views import curriculum_home_attention, curriculum_home_summary
from .teaching_quality import teaching_review
from .meetings.api.recordings_transcript_pdf import lecture_transcript
from .module_hours import module_target
from .catalogue.api import module_hours_workflows
from .catalogue_activity import catalogue_activity
from curriculum_api import delivery_dashboard
from curriculum_api.catalogue.api import free_course_authoring_views as free_course_authoring_views
from curriculum_api.catalogue.api import free_course_quiz_views as free_course_quiz_views
from curriculum_api.catalogue.api import free_course_catalogue_extras as free_course_catalogue_extras


urlpatterns = [
    path('curriculum/delivery-dashboard/', delivery_dashboard.overview, name='curriculum-delivery-dashboard'),
    path('curriculum/delivery-dashboard/sessions/', delivery_dashboard.sessions, name='curriculum-delivery-dashboard-sessions'),
    path(
        'curriculum/free-courses/authoring/',
        free_course_authoring_views.catalogue,
        name='free-course-authoring-catalogue',
    ),
    path(
        'curriculum/free-courses/authoring/summary/',
        free_course_catalogue_extras.summary,
        name='free-course-authoring-summary',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/archive/',
        free_course_catalogue_extras.archive,
        name='free-course-archive',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/learners/',
        free_course_catalogue_extras.learners,
        name='free-course-learners',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/learners/change/',
        free_course_catalogue_extras.change_learners,
        name='free-course-learners-change',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/learner-assignments/',
        free_course_catalogue_extras.learner_assignments_view,
        name='free-course-learner-assignments',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/learner-candidates/',
        free_course_catalogue_extras.learner_candidates,
        name='free-course-learner-candidates',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/learners/<str:enrolment_id>/progress/',
        free_course_catalogue_extras.learner_progress,
        name='free-course-learner-progress',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/restore/',
        free_course_catalogue_extras.restore,
        name='free-course-restore',
    ),
    path(
        'curriculum/free-courses/authoring/import-module/',
        free_course_authoring_views.import_module,
        name='free-course-authoring-import-module',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/authoring/',
        free_course_authoring_views.course,
        name='free-course-authoring-course',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/quizzes/',
        free_course_quiz_views.collection,
        name='free-course-quiz-collection',
    ),
    path(
        'curriculum/free-courses/<str:course_id>/quizzes/<int:quiz_id>/',
        free_course_quiz_views.detail,
        name='free-course-quiz-detail',
    ),
    path('curriculum/modules/<str:module_id>/weeks/<str:week_id>/web-points/', week_points, name='web-week-points'),
    path('curriculum/modules/<str:module_id>/weeks/<str:week_id>/studio-points/', studio_week_points, name='studio-week-points'),
    path('curriculum/modules/catalogue-activity/', catalogue_activity, name='module-catalogue-activity'),
    path('curriculum/modules/<str:module_id>/hours-target/', module_target, name='module-hours-target'),
    path('curriculum/module-hours/v2/preview/', module_hours_workflows.preview),
    path('curriculum/module-hours/v2/confirm/', module_hours_workflows.confirm),
    path('curriculum/module-hours/v2/defaults/', module_hours_workflows.defaults),
    path('curriculum/module-hours/v2/operations/', module_hours_workflows.operations),
    path('curriculum/learner-directory/counts/', learner_directory.counts),
    path('curriculum/learner-directory/learners/', learner_directory.learners),
    path('curriculum/learner-directory/progress/', learner_directory_details.progress),
    path('curriculum/learner-directory/membership/', learner_directory_details.membership),
    path('curriculum/modules/<str:module_id>/collaboration/', collaboration_configuration, name='module-collaboration'),
    path('curriculum/bulk-attendance/learners/', bulk_attendance_learners, name='curriculum-bulk-attendance-learners'),
    path('curriculum/bulk-attendance/cohorts/', bulk_attendance_cohorts, name='curriculum-bulk-attendance-cohorts'),
    path('curriculum/bulk-attendance/kbc-history/', bulk_attendance_kbc_history, name='curriculum-bulk-attendance-kbc-history'),
    path('curriculum/bulk-attendance/kbc-recent/', bulk_attendance_kbc_recent, name='curriculum-bulk-attendance-kbc-recent'),
    path('curriculum/bulk-attendance/kbc-month-records/', bulk_attendance_kbc_month_records, name='curriculum-bulk-attendance-kbc-month-records'),
    path('curriculum/bulk-attendance/day-learners/', bulk_attendance_day_learners, name='curriculum-bulk-attendance-day-learners'),
    path('curriculum/bulk-attendance/attendance/', bulk_attendance_save_attendance, name='curriculum-bulk-attendance-save-attendance'),
    path('curriculum/bulk-attendance/attendance/delete/', bulk_attendance_delete_attendance, name='curriculum-bulk-attendance-delete-attendance'),
    path('curriculum/bulk-attendance/live-day/', bulk_attendance_live_day, name='curriculum-bulk-attendance-live-day'),
    path('curriculum/bulk-attendance/live-day-records/', bulk_attendance_live_day_records, name='curriculum-bulk-attendance-live-day-records'),
    path('curriculum/bulk-attendance/live-month-records/', bulk_attendance_live_month_records, name='curriculum-bulk-attendance-live-month-records'),
    path('curriculum/modules/<str:module_id>/learners/<int:learner_id>/activities/<str:component_id>/status/', activity_status),
    path('curriculum/migrated-review-templates/', migrated_template_views.collection),
    path('curriculum/migrated-review-templates/preview/', migrated_template_views.preview),
    path('curriculum/migrated-review-templates/reset/', migrated_template_views.reset),
    path('curriculum/migrated-review-templates/<int:template_id>/', migrated_template_views.detail),
    path('curriculum/modules/<str:module_id>/session-results/', session_results.module_results),
    path('curriculum/modules/<str:module_id>/tutor-email/', tutor_notifications.module_tutor_email, name='curriculum-module-tutor-email'),
    # Several deliveries of one module, one mail. Carries no module id, so it
    # must stay above `curriculum/modules/<str:identifier>/` at the bottom of
    # this list -- that catch-all matches two segments and would otherwise read
    # "tutor-email" as a module id, exactly as `resolve-structures/` and
    # `archived/` are kept above it for the same reason.
    path('curriculum/modules/tutor-email/', tutor_notifications.modules_tutor_email, name='curriculum-modules-tutor-email'),
    # Every saved recording across modules, for the Recordings page. Read only.
    path('curriculum/session-recordings/calendar-matches/', recordings_calendar.calendar_matches),
    path('curriculum/session-recordings/quality/', teaching_review, name='teaching-quality-review'),
    path('curriculum/session-recordings/transcript.pdf', lecture_transcript, name='lecture-transcript-pdf'),
    path('curriculum/session-recordings/external-recordings/', recordings_external.external_recordings),
    path('curriculum/session-recordings/', recordings_library.recordings_library, name='curriculum-session-recordings'),
    path('curriculum/session-results/<str:series_id>/sync/', session_results.queue_sync),
    path('curriculum/session-results/<str:series_id>/sessions/<int:session_number>/', session_results.admin_session),
    path('curriculum/session-results/<str:series_id>/sessions/<int:session_number>/attachments/', upload_attachment),
    path('curriculum/session-results/<str:series_id>/sessions/<int:session_number>/day-results/', recordings_day.lecture_day_results),
    path('curriculum/session-results/<str:series_id>/sessions/<int:session_number>/attendance-alias/', session_results.link_attendance_alias),
    path('curriculum/session-results/<str:series_id>/sessions/<int:session_number>/attendance-correction/', session_attendance_correction),
    path('curriculum/session-results/<str:series_id>/artifacts/<str:artifact_id>/', session_results.admin_content),
    path('curriculum/session-results/<str:series_id>/artifacts/<str:artifact_id>/visibility/', session_results.recording_visibility),
    path('curriculum/session-results/<str:series_id>/sessions/<int:session_number>/attendance.csv', session_results.export_attendance),
    path('curriculum/session-results/<str:series_id>/sessions/<int:session_number>/attendance.pdf', session_results.export_attendance, {'file_format': 'pdf'}),
    path('curriculum/teams-directory/', search_teams_directory, name='curriculum-teams-directory'),
    path('curriculum/cohorts/<str:identifier>/learner-assignments/', learner_assignments.cohort_learner_assignments, name='curriculum-cohort-learner-assignments'),
    path('curriculum/modules/<str:identifier>/learner-assignments/', learner_assignments.module_learner_assignments, name='curriculum-module-learner-assignments'),
    path('curriculum/programmes/<str:programme_id>/reviews/', reviews.curriculum_programme_review_collection, name='curriculum-programme-reviews'),
    path('curriculum/programmes/<str:programme_id>/reviews/clone/', reviews.curriculum_review_clone, name='curriculum-programme-reviews-clone'),
    path('curriculum/programmes/<str:programme_id>/reviews/schedule/', review_schedule.curriculum_programme_review_schedule, name='curriculum-programme-reviews-schedule'),
    path('curriculum/programmes/<str:programme_id>/reviews/clashes/resolve/', review_schedule.curriculum_programme_review_clash_resolve, name='curriculum-programme-reviews-clash-resolve'),
    # Before the '<str:review_id>' route below, or 'types' is read as a review id.
    path('curriculum/review-types/', review_types.curriculum_review_type_collection, name='curriculum-review-types'),
    path('curriculum/review-types/<str:review_type_id>/', review_types.curriculum_review_type_detail, name='curriculum-review-type-detail'),
    path('curriculum/reviews/<str:review_id>/', reviews.curriculum_review_detail, name='curriculum-review-detail'),
    path('curriculum/overview/', views.curriculum_overview, name='curriculum-overview'),
    # The Archive page's one read: every archived record, a page at a time.
    path('curriculum/archive/', curriculum_archive_index, name='curriculum-archive-index'),
    path('curriculum/home-summary/', curriculum_home_summary, name='curriculum-home-summary'),
    path('curriculum/home-attention/', curriculum_home_attention, name='curriculum-home-attention'),
    path('curriculum/delivery-scope/', views.curriculum_delivery_scope, name='curriculum-delivery-scope'),
    path('curriculum/stats/', views.curriculum_stats, name='curriculum-stats'),
    # Polled by every open tab to notice a write made somewhere else. Kept next
    # to nothing in cost: one Redis read, no database.
    path('curriculum/cache-epoch/', views.curriculum_cache_epoch, name='curriculum-cache-epoch'),
    path('curriculum/revisions/', views.curriculum_record_revisions, name='curriculum-record-revisions'),
    # The record a drawer edits and its token, read together so they agree.
    path('curriculum/record-snapshot/', curriculum_record_snapshot, name='curriculum-record-snapshot'),
    # Module Builder live sync: the counters an open module watches, off unless
    # CURRICULUM_LIVE_SYNC=true. See module_live.
    path('curriculum/live/', curriculum_live, name='curriculum-live'),
    path('curriculum/preview/cohort-end-date/', views.curriculum_preview_cohort_end_date, name='curriculum-preview-cohort-end-date'),
    path('curriculum/preview/module-session-plan/', views.curriculum_preview_module_session_plan, name='curriculum-preview-module-session-plan'),
    path('curriculum/preview/tutor-availability/', views.curriculum_preview_tutor_availability, name='curriculum-preview-tutor-availability'),
    # The learner roster and the achievement roll-up are the same read at every
    # level of Programme -> Cohort -> Group -> Module -> Week. These two routes
    # take the scope as a query param; the per-level routes below are the same
    # thing addressed by path.
    path('curriculum/learner-roster/', views.curriculum_scope_learner_roster, name='curriculum-scope-learner-roster'),
    path('curriculum/learner-ksb-impact/', views.curriculum_scope_learner_ksb_impact, name='curriculum-scope-learner-ksb-impact'),
    path('curriculum/programmes/', views.curriculum_programme_collection, name='curriculum-programmes'),
    path('curriculum/programmes/tree/', views.curriculum_programme_tree_save, name='curriculum-programme-tree-save'),
    # Before the <identifier> detail route, or 'reorder' reads as a programme id.
    path('curriculum/programmes/reorder/', views.curriculum_programme_reorder, name='curriculum-programmes-reorder'),
    # Several cards' KSB numbers at once (?ids=a,b). Before <identifier> for the same reason.
    path('curriculum/programmes/ksb-stats/', curriculum_programmes_ksb_stats, name='curriculum-programmes-ksb-stats'),
    path('curriculum/free-courses/', free_course_authoring.catalogue, name='free-course-catalogue'),
    path('curriculum/free-courses/<str:course_id>/structure/', free_course_authoring.authoring, name='free-course-structure'),
    path('curriculum/free-courses/<str:course_id>/collaboration/', free_course_authoring.authoring, {'kind': 'collaboration'}, name='free-course-collaboration'),
    path('curriculum/free-courses/<str:course_id>/weeks/', free_course_authoring.authoring, {'kind': 'week'}, name='free-course-weeks'),
    path('curriculum/free-courses/<str:course_id>/weeks/<str:item_id>/', free_course_authoring.authoring, {'kind': 'week'}, name='free-course-week'),
    path('curriculum/free-courses/<str:course_id>/components/', free_course_authoring.authoring, {'kind': 'component'}, name='free-course-components'),
    path('curriculum/free-courses/<str:course_id>/components/<str:item_id>/', free_course_authoring.authoring, {'kind': 'component'}, name='free-course-component'),
    path('curriculum/free-programmes/<str:programme_id>/modules/', views.curriculum_free_programme_modules, name='curriculum-free-programme-modules'),
    path('curriculum/free-programmes/<str:programme_id>/convert/', views.curriculum_free_programme_convert, name='curriculum-free-programme-convert'),
    path('curriculum/free-programmes/<str:programme_id>/import-module/', views.curriculum_free_programme_import_module, name='curriculum-free-programme-import-module'),
    path('curriculum/programmes/<str:identifier>/detail/', views.curriculum_programme_tree_detail, name='curriculum-programme-tree-detail'),
    path('curriculum/programmes/<str:identifier>/detail/<str:section>/', views.curriculum_programme_detail_section, name='curriculum-programme-detail-section'),
    path('curriculum/programmes/<str:programme_id>/audit-assets/', programme_audit.programme_audit_assets, name='curriculum-programme-audit-assets'),
    path('curriculum/programme-audit/status/', programme_audit.programme_audit_status, name='curriculum-programme-audit-status'),
    path('curriculum/programme-audit/materials/', programme_audit.programme_audit_materials, name='curriculum-programme-audit-materials'),
    path('curriculum/programme-audit/materials/<slug:material_key>/', programme_audit.programme_audit_material, name='curriculum-programme-audit-material'),
    path('curriculum/programmes/<str:programme_id>/ksb-coverage/', views.curriculum_programme_ksb_coverage, name='curriculum-programme-ksb-coverage'),
    # The card's KSB numbers on their own. Kept off /curriculum/programmes/ so a
    # list of thirty programmes does not wait on thirty authoring-tree reads.
    path('curriculum/programmes/<str:programme_id>/ksb-stats/', views.curriculum_programme_ksb_stats, name='curriculum-programme-ksb-stats'),
    path('curriculum/programmes/<str:programme_id>/learner-ksb-impact/', views.curriculum_programme_learner_ksb_impact, name='curriculum-programme-learner-ksb-impact'),
    path('curriculum/programmes/<str:programme_id>/ksb-achievement/', views.curriculum_programme_ksb_achievement, name='curriculum-programme-ksb-achievement'),
    path('curriculum/programmes/<str:programme_id>/ksb-achievement/<path:ksb_definition_id>/consumptions/', views.curriculum_programme_ksb_achievement_consumptions, name='curriculum-programme-ksb-achievement-consumptions'),
    path('curriculum/programmes/<str:programme_id>/learner-roster/', views.curriculum_programme_learner_roster, name='curriculum-programme-learner-roster'),
    path('curriculum/programmes/<str:programme_id>/cohorts/', views.curriculum_programme_cohort_collection, name='curriculum-programme-cohorts'),
    path('curriculum/programmes/<str:identifier>/restore/', views.curriculum_programme_restore, name='curriculum-programme-restore'),
    path('curriculum/programmes/<str:identifier>/', views.curriculum_programme_detail, name='curriculum-programme-detail'),
    path('curriculum/quality/audit-trail/', quality.curriculum_quality_audit_trail, name='curriculum-quality-audit-trail'),
    # Who used the LMS, as opposed to what they changed. The record endpoint is
    # written to by the browser on navigation; the two reads answer the Audit
    # Trail's People view, for one workspace or for all of them.
    #
    # Served under two sets of names. The `curriculum/activity/...` paths are
    # the ones already in production and keep working unchanged. The
    # `activity/...` paths are the system-wide names the admin Audit Trail
    # calls. They are the same views: the scope is a query parameter
    # (`?workspace=`), never a second implementation.
    #
    # Both stay below the `curriculum_api/` prefix on purpose -- production
    # LiteSpeed forwards the established `*_api` prefixes to Django and an
    # unknown one falls through to the SPA, so a new prefix would be a
    # deployment change rather than a code change.
    path('curriculum/activity/record/', activity.curriculum_activity_record, name='curriculum-activity-record'),
    path('curriculum/activity/people/', activity.curriculum_activity_people, name='curriculum-activity-people'),
    path('curriculum/activity/people/<str:email>/', activity.curriculum_activity_person, name='curriculum-activity-person'),
    path('activity/record/', system_activity.activity_record, name='system-activity-record'),
    path('activity/people/', system_activity.activity_people, name='system-activity-people'),
    path('activity/people/<str:email>/', system_activity.activity_person, name='system-activity-person'),
    path('curriculum/quality/versions/', quality.curriculum_quality_versions, name='curriculum-quality-versions'),
    path('curriculum/quality/versions/<str:entity_type>/<path:entity_id>/', quality.curriculum_quality_record_history, name='curriculum-quality-record-history'),
    path('curriculum/standards/', views.curriculum_standards, name='curriculum-standards'),
    path('curriculum/standards/<str:identifier>/', views.curriculum_standard_detail, name='curriculum-standard-detail'),
    path('curriculum/modules/', tracked_save(views.curriculum_module_collection, 'module'), name='curriculum-modules'),
    path('curriculum/modules/resolve-structures/', views.curriculum_module_structure_resolve, name='curriculum-module-structure-resolve'),
    # Before the '<str:identifier>' route below, or 'archived' is read as a module id.
    path('curriculum/modules/archived/', views.curriculum_archived_modules, name='curriculum-modules-archived'),
    path('curriculum/modules/<str:module_catalogue_id>/archived-structure/', views.curriculum_archived_module_structure, name='curriculum-module-archived-structure'),
    path('curriculum/modules/<str:identifier>/restore/', views.curriculum_module_restore, name='curriculum-module-restore'),
    path('curriculum/modules/<str:module_catalogue_id>/structure/', tracked_save(views.curriculum_module_structure, 'module'), name='curriculum-module-structure'),
    # What changed since the copy an open Module Builder holds (read-only POST).
    path('curriculum/modules/<str:module_catalogue_id>/changes/', curriculum_module_changes, name='curriculum-module-changes'),
    path('curriculum/modules/<str:module_catalogue_id>/settings/', views.curriculum_module_settings, name='curriculum-module-settings'),
    path('curriculum/modules/<str:module_catalogue_id>/convert-free-course/', convert_free_course, name='curriculum-convert-free-course'),
    path('curriculum/modules/<str:module_catalogue_id>/session-plan/', views.curriculum_module_session_plan, name='curriculum-module-session-plan'),
    path('curriculum/modules/<str:module_catalogue_id>/ai-material/', views.curriculum_module_ai_material, name='curriculum-module-ai-material'),
    path('curriculum/modules/<str:module_catalogue_id>/teams-meetings/restore/', teams_staff_required(views.curriculum_module_teams_meeting_restore), name='curriculum-module-teams-meeting-restore'),
    path('curriculum/modules/<str:module_catalogue_id>/teams-links/', teams_staff_required(views.curriculum_module_teams_links_replace), name='curriculum-module-teams-links-replace'),
    path('curriculum/modules/<str:module_catalogue_id>/teams-existing-series/', teams_staff_required(existing_series), name='curriculum-module-teams-existing-series'),
    # A one-off meeting on a single week, with its own organiser and guests.
    # Separate from the module's calendar above in both directions -- see
    # teams_week_meeting.py.
    path('curriculum/modules/<str:module_catalogue_id>/week-teams-meetings/', teams_staff_required(curriculum_week_teams_meeting), name='curriculum-week-teams-meeting'),
    path('curriculum/modules/<str:module_catalogue_id>/week-teams-meetings/<str:live_session_id>/', teams_staff_required(curriculum_week_teams_meeting_detail), name='curriculum-week-teams-meeting-detail'),
    path('curriculum/modules/<str:module_catalogue_id>/live-session-meeting-scope/', teams_staff_required(curriculum_live_session_meeting_scope), name='curriculum-live-session-meeting-scope'),
    path('curriculum/modules/<str:module_catalogue_id>/meeting-invitees/', views.curriculum_module_meeting_invitees, name='curriculum-module-meeting-invitees'),
    path('curriculum/modules/<str:module_catalogue_id>/ksb-coverage/', views.curriculum_module_ksb_coverage, name='curriculum-module-ksb-coverage'),
    # A module has no roster of its own: these report the learners in the group
    # that delivers it, and what they achieved against this module's components.
    path('curriculum/modules/<str:module_catalogue_id>/learner-roster/', views.curriculum_module_learner_roster, name='curriculum-module-learner-roster'),
    path('curriculum/modules/<str:module_catalogue_id>/learner-ksb-impact/', views.curriculum_module_learner_ksb_impact, name='curriculum-module-learner-ksb-impact'),
    path('curriculum/modules/<str:module_catalogue_id>/components/<str:component_id>/', tracked_save(views.curriculum_module_component_detail, 'module'), name='curriculum-module-component-detail'),
    path('curriculum/modules/<str:module_catalogue_id>/weeks/<str:week_id>/', views.curriculum_module_week_detail, name='curriculum-module-week-detail'),
    path('curriculum/modules/<str:identifier>/', views.curriculum_module_detail, name='curriculum-module-detail'),
    path('curriculum/module-catalogue/', tracked_save(views.curriculum_module_collection, 'module'), name='curriculum-module-catalogue'),
    path('curriculum/module-catalogue/<str:identifier>/', views.curriculum_module_detail, name='curriculum-module-catalogue-detail'),
    path('curriculum/week-templates/', tracked_save(views.curriculum_week_template_collection, 'template'), name='curriculum-week-templates'),
    path('curriculum/week-templates/<str:identifier>/', tracked_save(views.curriculum_week_template_detail, 'template'), name='curriculum-week-template-detail'),
    path('curriculum/videos/<str:kind>/<str:target_id>/<str:component_id>/', component_video, name='curriculum-component-video'),
    path('curriculum/week-components/<str:component_id>/upload/', views.curriculum_week_component_upload, name='curriculum-week-component-upload'),
    # Must precede curriculum/components/<component_id>/, or "library" would be
    # captured as a component id.
    path('curriculum/components/library/', views.curriculum_component_library, name='curriculum-component-library'),
    path('curriculum/components/summary/', views.curriculum_component_summary, name='curriculum-component-summary'),
    path('curriculum/components/', tracked_save(views.curriculum_component_collection, 'component'), name='curriculum-components'),
    path('curriculum/components/<str:component_id>/upload/', views.curriculum_component_upload, name='curriculum-component-upload'),
    path('curriculum/components/<str:component_id>/', tracked_save(views.curriculum_component_detail, 'component'), name='curriculum-component-detail'),
    path('curriculum/teams-meetings/', teams_staff_required(teams_meeting_collection), name='curriculum-teams-meeting'),
    path('curriculum/teams-meetings/create-status/', teams_create_status, name='curriculum-teams-create-status'),
    path('curriculum/teams-meetings/create-draft/', teams_staff_required(teams_create_draft), name='curriculum-teams-create-draft'),
    path('curriculum/teams-meetings/summary/', views.curriculum_teams_meeting_summary, name='curriculum-teams-meeting-summary'),
    path('curriculum/live-sessions/occurrences/', views.curriculum_live_session_occurrences, name='curriculum-live-session-occurrences'),
    path('curriculum/teams-meetings/<str:live_session_id>/schedule/', teams_staff_required(views.curriculum_teams_meeting_schedule), name='curriculum-teams-meeting-schedule'),
    path('curriculum/teams-meetings/<str:live_session_id>/off-schedule-runs/', teams_staff_required(views.curriculum_teams_meeting_off_schedule_runs), name='curriculum-teams-meeting-off-schedule-runs'),
    path('curriculum/teams-meetings/<str:live_session_id>/schedule-email/', schedule_email, name='curriculum-teams-schedule-email'),
    path('curriculum/teams-meetings/<str:live_session_id>/forward-email/', forward_schedule_email, name='curriculum-teams-forward-email'),
    path('curriculum/teams-meetings/<str:live_session_id>/calendar-state/', sync_calendar_state, name='curriculum-teams-calendar-state'),
    path('curriculum/teams-meetings/<str:live_session_id>/refresh-people/', teams_people_refresh, name='curriculum-teams-people-refresh'),
    path('curriculum/teams-meetings/<str:live_session_id>/actions/', calendar_action, name='curriculum-teams-calendar-action'),
    path('curriculum/teams-meetings/<str:live_session_id>/compare-attendees/', teams_meeting_attendee_comparison, name='curriculum-teams-compare-attendees'),
    path('curriculum/teams-meetings/<str:live_session_id>/permission-check/', teams_meeting_permission_check, name='curriculum-teams-permission-check'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-participants/', imported_meeting_participants, name='curriculum-teams-imported-participants'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/connection/', imported_calendar_connection, name='curriculum-teams-imported-calendar-connection'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/connect/', imported_calendar_connect, name='curriculum-teams-imported-calendar-connect'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/preview/', imported_calendar_update, {'stage': 'preview'}, name='curriculum-teams-imported-calendar-preview'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/confirm/', imported_calendar_update, {'stage': 'confirm'}, name='curriculum-teams-imported-calendar-confirm'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/status/', imported_calendar_update, {'stage': 'status'}, name='curriculum-teams-imported-calendar-status'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/edit-read/', imported_calendar_update, {'stage': 'edit-read'}, name='curriculum-teams-imported-edit-read'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/edit-preview/', imported_calendar_update, {'stage': 'edit-preview'}, name='curriculum-teams-imported-edit-preview'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/edit-confirm/', imported_calendar_update, {'stage': 'edit-confirm'}, name='curriculum-teams-imported-edit-confirm'),
    path('curriculum/teams-meetings/<str:live_session_id>/imported-calendar/edit-status/', imported_calendar_update, {'stage': 'edit-status'}, name='curriculum-teams-imported-edit-status'),
    path('curriculum/teams-meetings/<str:live_session_id>/dial-in/', teams_staff_required(teams_meeting_dial_in), name='curriculum-teams-dial-in'),
    path('curriculum/teams-meetings/<str:live_session_id>/retry-options/', teams_meeting_options_retry, name='curriculum-teams-retry-options'),
    path('curriculum/teams-meetings/<str:live_session_id>/occurrences/<int:session_number>/schedule/', teams_staff_required(views.curriculum_teams_meeting_occurrence_schedule), name='curriculum-teams-meeting-occurrence-schedule'),
    path('curriculum/teams-meetings/<str:live_session_id>/occurrences/<str:occurrence_id>/join/', views.curriculum_teams_meeting_join, name='curriculum-teams-meeting-join'),
    path('curriculum/teams-meetings/<str:live_session_id>/artifacts/', views.curriculum_teams_meeting_artifacts, name='curriculum-teams-meeting-artifacts'),
    path('curriculum/teams-meetings/<str:live_session_id>/artifacts/<str:artifact_id>/content/', views.curriculum_teams_meeting_artifact_content, name='curriculum-teams-meeting-artifact-content'),
    path('curriculum/teams-meetings/<str:live_session_id>/artifacts/<str:artifact_id>/recording-events/', views.curriculum_teams_recording_events, name='curriculum-teams-recording-events'),
    path('curriculum/presentations/slides/', views.curriculum_presentation_slides, name='curriculum-presentation-slides'),
    path('curriculum/uploads/<path:path>', views.curriculum_uploaded_file, name='curriculum-uploaded-file'),
    path('curriculum/module-uploads/<str:module_catalogue_id>/', module_uploaded_files, name='curriculum-module-uploaded-files'),
    path('office-preview/<str:token>/<str:filename>', views.curriculum_office_preview_file, name='curriculum-office-preview-file'),
    path('curriculum/weeks/<str:week_id>/ksb-coverage/', views.curriculum_week_ksb_coverage, name='curriculum-week-ksb-coverage'),
    path('curriculum/weeks/<str:week_id>/learner-roster/', views.curriculum_week_learner_roster, name='curriculum-week-learner-roster'),
    path('curriculum/weeks/<str:week_id>/learner-ksb-impact/', views.curriculum_week_learner_ksb_impact, name='curriculum-week-learner-ksb-impact'),
    path('curriculum/ksb-mappings/<str:mapping_id>/', views.curriculum_ksb_mapping_detail, name='curriculum-ksb-mapping-detail'),
    path('curriculum/ksb-coverage/', views.curriculum_ksb_coverage, name='curriculum-ksb-coverage'),
    path('curriculum/ksb-coverage/trace/<str:ksb_id>/', views.curriculum_ksb_trace, name='curriculum-ksb-trace'),
    path('curriculum/readiness/ksb-coverage/', views.curriculum_readiness_validation, name='curriculum-readiness-ksb-coverage'),
    path('curriculum/ksb-frameworks/', views.curriculum_ksb_framework_collection, name='curriculum-ksb-frameworks'),
    path('curriculum/ksb-frameworks/<str:identifier>/', views.curriculum_ksb_framework_detail, name='curriculum-ksb-framework-detail'),
    path('curriculum/ksb-profiles/', views.curriculum_ksb_framework_collection, name='curriculum-ksb-profiles'),
    path('curriculum/ksb-profiles/<str:identifier>/', views.curriculum_ksb_framework_detail, name='curriculum-ksb-profile-detail'),
    path('curriculum/ksb-sets/', views.curriculum_ksb_sets, name='curriculum-ksb-sets'),
    path('curriculum/ksb-sets/<str:identifier>/definitions/', views.curriculum_ksb_set_definitions, name='curriculum-ksb-set-definitions'),
    path('curriculum/cohorts/', views.curriculum_cohort_collection, name='curriculum-cohorts'),
    # Before the '<str:identifier>' routes below, or 'archived' is read as a cohort id.
    path('curriculum/cohorts/archived/', views.curriculum_archived_cohorts, name='curriculum-cohorts-archived'),
    path('curriculum/cohorts/<str:cohort_id>/learner-roster/', views.curriculum_cohort_learner_roster, name='curriculum-cohort-learner-roster'),
    path('curriculum/cohorts/<str:cohort_id>/learner-ksb-impact/', views.curriculum_cohort_learner_ksb_impact, name='curriculum-cohort-learner-ksb-impact'),
    path('curriculum/cohorts/<str:cohort_id>/groups/', views.curriculum_cohort_group_collection, name='curriculum-cohort-groups'),
    path('curriculum/cohorts/<str:identifier>/restore/', views.curriculum_cohort_restore, name='curriculum-cohort-restore'),
    path('curriculum/cohorts/<str:identifier>/', views.curriculum_cohort_detail, name='curriculum-cohort-detail'),
    path('curriculum/groups/', views.curriculum_group_collection, name='curriculum-groups'),
    path('curriculum/groups/archived/', views.curriculum_archived_groups, name='curriculum-groups-archived'),
    # Declared before the <identifier> route below, which would otherwise
    # capture these as group ids.
    path('curriculum/groups/<str:group_id>/learner-roster/', views.curriculum_group_learner_roster, name='curriculum-group-learner-roster'),
    path('curriculum/groups/<str:group_id>/learner-ksb-impact/', views.curriculum_group_learner_ksb_impact, name='curriculum-group-learner-ksb-impact'),
    path('curriculum/groups/<str:identifier>/restore/', views.curriculum_group_restore, name='curriculum-group-restore'),
    path('curriculum/groups/<str:identifier>/', views.curriculum_group_detail, name='curriculum-group-detail'),
    path('curriculum/groups/<str:identifier>/modules/', views.curriculum_group_modules, name='curriculum-group-modules'),
    path('curriculum/sessions/', views.curriculum_session_collection, name='curriculum-sessions'),
    path('curriculum/sessions/<str:identifier>/', views.curriculum_session_detail, name='curriculum-session-detail'),
    path('curriculum/staffing/', views.curriculum_staffing_collection, name='curriculum-staffing'),
    path('curriculum/staffing/<str:identifier>/', views.curriculum_staffing_detail, name='curriculum-staffing-detail'),
    path('curriculum/country-calendars/', calendar_endpoints.country_calendars, name='country-calendars'),
    path('curriculum/country-calendars/sync/', calendar_endpoints.sync_country_calendars, name='country-calendars-sync'),
    path('curriculum/holidays/', views.curriculum_holiday_collection, name='curriculum-holidays'),
    path('curriculum/holidays/<str:identifier>/', views.curriculum_holiday_detail, name='curriculum-holiday-detail'),
    # The GOV.UK half of the calendar on its own, in the feed's own shape
    # (title, notes, bunting) rather than the label/start/end one the rest of
    # the curriculum reads holidays through. Read-only: these are not authored
    # here, they are mirrored, and the two routes below are how the mirror is
    # kept current and how it reports what GOV.UK changed.
    path('curriculum/england-holidays/', views.curriculum_england_holidays, name='curriculum-england-holidays'),
    # Declared before nothing in particular -- there is no <identifier> route on
    # england-holidays -- but kept adjacent so the three read as one feature.
    path('curriculum/england-holidays/syncs/', views.curriculum_england_holiday_syncs, name='curriculum-england-holiday-syncs'),
    path('curriculum/england-holidays/refresh/', views.curriculum_england_holidays_refresh, name='curriculum-england-holidays-refresh'),
    # The tutor workspace's own read: assigned modules + the next live session.
    # Declared before the <identifier> route below, which would otherwise
    # capture 'tutor-workspace' as a tutor id.
    path('curriculum/tutor-workspace/', views.curriculum_tutor_workspace, name='curriculum-tutor-workspace'),
    path('curriculum/tutors/', views.curriculum_tutors, name='curriculum-tutors'),
    path('curriculum/tutors/<str:identifier>/', views.curriculum_tutor_detail, name='curriculum-tutor-detail'),
    path('curriculum/coaches/', views.curriculum_coaches, name='curriculum-coaches'),
]
