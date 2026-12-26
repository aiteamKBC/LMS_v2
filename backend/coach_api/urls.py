from django.urls import path
from .migrated_reopening_views import reopen_review, coach_revision_pdf

from .ai_marking import coach_marking_ai_feedback, coach_marking_ai_prompt
from .csrf import coach_csrf_token
from .recordings_api import coaching_recordings_calendar, coaching_recording_session, coaching_recording_content, coaching_recordings_learners, coaching_saved_evidence_download, coaching_saved_evidence_pdf
from .recordings_quality_api import coaching_quality_suggestion
from .quality_review_api import review_context, reviews, effectiveness, review_detail, review_image, review_document, review_attachment, review_evidence_file
from .quality_review_tickets import collection as quality_review_tickets, detail as quality_review_ticket, files as quality_review_ticket_files
from .quality_form_api import quality_form, quality_forms
from .recordings_link_api import coaching_linked_meeting
from .completion_api import completion_notifications
from .bulk_attendance import coach_bulk_attendance
from .review_attendance_links import review_attendance_links
from .attendance_loading import coach_attendance_options, coach_attendance_group, coach_attendance_session, coach_attendance_sessions, coach_attendance_context
from . import personal_learning
from . import monthly_logs
from . import outlook_review_links
from .review_meeting_evidence import review_evidence
from .next_mcm_selection import next_mcm_selection
from . import extra_activities
from . import extra_activity_ai
from . import unmatched_attendance
from . import presentations
from . import lms_support_tickets
from .support_tickets import (
    coach_support_ticket_notes,
    coach_support_ticket_status,
    coach_support_ticket_wellbeing_report,
    coach_support_tickets,
)
from .meeting_reminders import coach_meeting_reminder
from .enrolment_documents import (
    coach_enrolment_document,
    coach_enrolment_documents,
)
from .review_pdf import coach_mcm_pdf
from .review_transcript_pdf import coach_review_transcript_pdf
from .previous_review_transcript_pdf import previous_review_transcript_pdf
from .migrated_completion_views import (
    migrated_review_submit, migrated_review_coach_sign, progress_review_summary_save,
    migrated_review_complete, migrated_review_generate_pdf,
)
from .migrated_intelligence_views import (
    migrated_review_intelligence, migrated_review_check_session, migrated_review_summary,
)
from .migrated_summary_upload import migrated_review_summary_upload
from .migrated_quality_summary import migrated_review_teams_summary
from .migrated_progress_views import migrated_review_progress
from .dashboard_view import coach_dashboard, coach_dashboard_section
from .dashboard_activity_plan import coach_dashboard_activity_plan, coach_dashboard_activity_plans
from .activity_plan_stream import activity_plan_stream
from .case_file import case_file_section, case_file_ksb_detail, case_file_learning_module
from .views import (
    coach_automatic_review_session,
    coach_attendance,
    coach_attendance_details,
    coach_manual_attendance,
    coach_source_attendance,
    coach_learner_case_file,
    coach_learner_case_file_next_session,
    coach_learner_case_file_reviews,
    coach_absence_reports,
    coach_caseload,
    coach_caseload_coach_rag,
    coach_directory,
    coach_directory_calendar,
    coach_evidence_awaiting_review,
    coach_marking_queue,
    coach_imported_review_history,
    coach_monthly_activity,
    coach_review_availability,
    coach_review_outlook_reconcile,
    coach_review_instance_answers,
    coach_review_instance_complete,
    coach_review_instance_progress,
    coach_review_instance_detail,
    coach_review_instance_initialize,
    coach_review_instance_adopt_booking,
    coach_review_instance_book,
    coach_review_instance_local_status,
    coach_review_instance_previous,
    coach_review_instance_for_event,
    coach_review_instance_mark_in_progress_manually,
    coach_review_instance_meeting_summary,
    coach_review_instance_reopen,
    coach_review_instance_signature,
    coach_aptem_review_reconciliation_preview,
    coach_review_learner_addition_templates,
    coach_review_learner_additions_create,
    coach_timetable_event_artifact_content,
    coach_timetable_event_artifacts,
    coach_timetable_event_summary,
    coach_timetable_event_action,
    coach_timetable_book_event,
    coach_timetable_schedule_event,
    coach_timetable,
)


urlpatterns = [
    path('coach/dashboard/activity-plan-events', activity_plan_stream, name='coach-activity-plan-events'),
    path('coach/attendance/unmatched', unmatched_attendance.inbox, name='coach-unmatched-attendance'),
    path('coach/attendance/unmatched/<str:series_id>/<int:session_number>/link', unmatched_attendance.link, name='coach-unmatched-link'),
    path('coach/extra-activities', extra_activities.activities, name='coach-extra-activities'),
    path('coach/extra-activities/<uuid:activity_id>', extra_activities.activity_detail,
         name='coach-extra-activity-detail'),
    path('coach/extra-activities/<uuid:activity_id>/ai-prompt', extra_activity_ai.activity_ai_prompt,
         name='coach-extra-activity-ai-prompt'),
    path('coach/extra-activities/<uuid:activity_id>/ai-feedback', extra_activity_ai.activity_ai_feedback,
         name='coach-extra-activity-ai-feedback'),
    path('coach/extra-activities/learners', extra_activities.learners, name='coach-extra-activities-learners'),
    path('coach/completion-notifications', completion_notifications, name='coach-completion-notifications'),
    path('coaching-recordings/meetings/<str:identity>', coaching_linked_meeting, name='coaching-linked-meeting'),
    path('coaching-recordings/quality/context', review_context, name='coaching-quality-context'),
    path('coaching-recordings/quality/form', quality_form, name='coaching-quality-form'),
    path('coaching-recordings/quality/forms', quality_forms, name='coaching-quality-forms'),
    path('coaching-recordings/quality/reviews', reviews, name='coaching-quality-reviews'),
    path('coaching-recordings/quality/effectiveness', effectiveness, name='coaching-quality-effectiveness'),
    path('coaching-recordings/quality/tickets', quality_review_tickets, name='coaching-quality-tickets'),
    path('coaching-recordings/quality/tickets/<uuid:review_id>', quality_review_ticket, name='coaching-quality-ticket'),
    path('coaching-recordings/quality/tickets/<uuid:review_id>/files', quality_review_ticket_files, name='coaching-quality-ticket-files'),
    path('coaching-recordings/quality/reviews/<uuid:review_id>', review_detail, name='coaching-quality-detail'),
    path('coaching-recordings/quality/reviews/<uuid:review_id>/pdf', review_document, name='coaching-quality-pdf'),
    path('coaching-recordings/quality/reviews/<uuid:review_id>/documents/<int:version>', review_attachment, name='coaching-quality-attachment'),
    path('coaching-recordings/quality/reviews/<uuid:review_id>/images', review_image, name='coaching-quality-images'),
    path('coaching-recordings/quality/reviews/<uuid:review_id>/images/<uuid:image_id>', review_image, name='coaching-quality-image'),
    path('coaching-recordings/quality/reviews/<uuid:review_id>/files', review_evidence_file, name='coaching-quality-files'),
    path('coaching-recordings/quality/reviews/<uuid:review_id>/files/<uuid:file_id>', review_evidence_file, name='coaching-quality-file'),
    path('coaching-recordings/calendar', coaching_recordings_calendar, name='coaching-recordings-calendar'),
    path('coaching-recordings/learners', coaching_recordings_learners, name='coaching-recordings-learners'),
    path('coaching-recordings/session', coaching_recording_session, name='coaching-recording-session'),
    path('coaching-recordings/recording', coaching_recording_content, name='coaching-recording-content'),
    path('coaching-recordings/evidence', coaching_saved_evidence_download, name='coaching-saved-evidence-download'),
    path('coaching-recordings/pdf', coaching_saved_evidence_pdf, name='coaching-saved-evidence-pdf'),
    path('coach/monthly-logs/learners', monthly_logs.learners, name='coach-monthly-log-learners'),
    path('coach/monthly-logs/<int:learner_id>', monthly_logs.learner_year, name='coach-monthly-log-year'),
    path('coach/monthly-logs/<int:learner_id>/<str:month>', monthly_logs.learner_month, name='coach-monthly-log-month'),
    path('coach/case-file/<int:learner_id>/profile', case_file_section, name='case-file-profile'),
    path('coach/case-file/<int:learner_id>/learning-plan/module/<str:module_id>/week/<str:week_id>', case_file_learning_module, name='case-file-learning-week'),
    path('coach/case-file/<int:learner_id>/learning-plan/module/<str:module_id>', case_file_learning_module, name='case-file-learning-module'),
    path('coach/case-file/<int:learner_id>/ksbs/<str:code>', case_file_ksb_detail, name='case-file-ksb-detail'),
    path('coach/case-file/<int:learner_id>/<str:section>', case_file_section, name='case-file-section'),
    path('migrated-reviews/<str:review_id>/progress', migrated_review_progress, name='migrated-review-progress'),
    path('coach/timetable/events/<str:event_key>/transcript-pdf/<str:artifact_id>', coach_review_transcript_pdf, name='coach-review-transcript-pdf'),
    path('migrated-reviews/<str:review_id>/intelligence', migrated_review_intelligence, name='migrated-review-intelligence'),
    path('migrated-reviews/<str:review_id>/check-session', migrated_review_check_session, name='migrated-review-check-session'),
    path('migrated-reviews/<str:review_id>/summary', migrated_review_summary, name='migrated-review-summary'),
    path('migrated-reviews/<str:review_id>/summary/from-upload', migrated_review_summary_upload, name='migrated-review-summary-upload'),
    path('migrated-reviews/<str:review_id>/summary/from-teams', migrated_review_teams_summary, name='migrated-review-teams-summary'),
    path('migrated-reviews/<str:review_id>/summary/finalise', progress_review_summary_save, name='progress-review-summary-save'),
    path('migrated-reviews/<str:review_id>/submit', migrated_review_submit, name='migrated-review-submit'),
    path('migrated-reviews/<str:review_id>/reopen', reopen_review, name='migrated-review-reopen'),
    path('migrated-reviews/<str:review_id>/revisions/<int:number>/pdf', coach_revision_pdf, name='migrated-review-revision-pdf'),
    path('migrated-reviews/<str:review_id>/coach-sign', migrated_review_coach_sign, name='migrated-review-coach-sign'),
    path('migrated-reviews/<str:review_id>/complete', migrated_review_complete, name='migrated-review-complete'),
    path('migrated-reviews/<str:review_id>/generate-pdf', migrated_review_generate_pdf, name='migrated-review-generate-pdf'),
    path('coach/personal-marking', personal_learning.marking),
    path('coach/personal-marking/<uuid:submission_id>', personal_learning.marking),
    path('coach/personal-marking/<uuid:submission_id>/presentation', presentations.download, {'personal': True}, name='coach-personal-presentation'),
    path('coach/personal-marking/<uuid:submission_id>/evidence', personal_learning.evidence),
    path('coach/personal-marking/<uuid:submission_id>/evidence/<uuid:file_id>', personal_learning.evidence),
    path('csrf', coach_csrf_token, name='coach-csrf'),
    path('coaching-recordings/quality', coaching_quality_suggestion, name='coaching-quality-suggestion'),
    path('coaches', coach_directory, name='coach-directory'),
    path('coaches/calendar', coach_directory_calendar, name='coach-directory-calendar'),
    path('coach/dashboard', coach_dashboard, name='coach-dashboard'),
    path('coach/dashboard/summary', coach_dashboard_section, {"section": "summary"}, name='coach-dashboard-summary'),
    path('coach/dashboard/learners', coach_dashboard_section, {"section": "learners"}, name='coach-dashboard-learners'),
    path('coach/dashboard/learners/<int:learner_id>/activity-plan', coach_dashboard_activity_plan, name='coach-dashboard-activity-plan'),
    path('coach/dashboard/activity-plans', coach_dashboard_activity_plans, name='coach-dashboard-activity-plans'),
    path('coach/dashboard/meetings', coach_dashboard_section, {"section": "meetings"}, name='coach-dashboard-meetings'),
    path('coach/dashboard/risk', coach_dashboard_section, {"section": "risk"}, name='coach-dashboard-risk'),
    path('coach/learners/<int:learner_id>/case-file', coach_learner_case_file, name='coach-learner-case-file'),
    path('coach/learners/<int:learner_id>/next-session', coach_learner_case_file_next_session, name='coach-learner-case-file-next-session'),
    path('coach/learners/<int:learner_id>/reviews', coach_learner_case_file_reviews, name='coach-learner-case-file-reviews'),
    # Enrolment Documents tab: review documents viewed and downloaded
    # read-only in Case File (coach_api/caseload/api/enrolment_documents.py).
    path('coach/learners/<int:learner_id>/enrolment-documents', coach_enrolment_documents, name='coach-enrolment-documents'),
    path('coach/learners/<int:learner_id>/enrolment-documents/<str:event_key>', coach_enrolment_document, name='coach-enrolment-document'),
    path('coach/caseload', coach_caseload, name='coach-caseload'),
    path('coach/imported-review-history', coach_imported_review_history, name='coach-imported-review-history'),
    path('coach/caseload/<int:learner_id>/coach-rag', coach_caseload_coach_rag, name='coach-caseload-coach-rag'),
    path('coach/attendance', coach_attendance, name='coach-attendance'),
    path('coach/attendance/options', coach_attendance_options, name='coach-attendance-options'),
    path('coach/attendance/context', coach_attendance_context, name='coach-attendance-context'),
    path('coach/attendance/group', coach_attendance_group, name='coach-attendance-group'),
    path('coach/attendance/sessions', coach_attendance_sessions, name='coach-attendance-sessions'),
    path('coach/attendance/session', coach_attendance_session, name='coach-attendance-session'),
    path('coach/attendance/bulk', coach_bulk_attendance, name='coach-bulk-attendance'),
    path('coach/attendance/details', coach_attendance_details, name='coach-attendance-details'),
    path('coach/attendance/manual', coach_manual_attendance, name='coach-manual-attendance-create'),
    path('coach/attendance/manual/<int:record_id>', coach_manual_attendance, name='coach-manual-attendance-detail'),
    path('coach/attendance/source', coach_source_attendance, name='coach-source-attendance'),
    path('coach/absence-reports', coach_absence_reports, name='coach-absence-reports'),
    path('coach/evidence-awaiting-review', coach_evidence_awaiting_review, name='coach-evidence-awaiting-review'),
    path('coach/support-tickets', coach_support_tickets, name='coach-support-tickets'),
    path('coach/lms-support-tickets', lms_support_tickets.collection),
    path('coach/lms-support-tickets/<uuid:ticket_id>', lms_support_tickets.detail),
    path('coach/lms-support-tickets/<uuid:ticket_id>/attachments/<uuid:attachment_id>', lms_support_tickets.attachment),
    path('coach/support-tickets/<int:ticket_id>/status', coach_support_ticket_status, name='coach-support-ticket-status'),
    path('coach/support-tickets/<int:ticket_id>/notes', coach_support_ticket_notes, name='coach-support-ticket-notes'),
    path('coach/support-tickets/<int:ticket_id>/wellbeing-report', coach_support_ticket_wellbeing_report, name='coach-support-ticket-wellbeing-report'),
    path('coach/marking-queue', coach_marking_queue, name='coach-marking-queue'),
    path('coach/marking-queue/<uuid:submission_id>', coach_marking_queue, name='coach-marking-submission'),
    path('coach/marking-queue/<uuid:submission_id>/presentation', presentations.download, name='coach-submission-presentation'),
    path('coach/marking-queue/<uuid:submission_id>/ai-feedback', coach_marking_ai_feedback, name='coach-marking-ai-feedback'),
    path('coach/marking-queue/<uuid:submission_id>/ai-prompt', coach_marking_ai_prompt, name='coach-marking-ai-prompt'),
    path('coach/monthly-activity', coach_monthly_activity, name='coach-monthly-activity'),
    path('coach/timetable', coach_timetable, name='coach-timetable'),
    path('coach/timetable/outlook', outlook_review_links.calendar_feed),
    path('coach/timetable/outlook/link', outlook_review_links.link),
    path('coach/review-meeting-evidence', review_evidence, name='coach-review-meeting-evidence'),
    path('coach/timetable/booking/manage', outlook_review_links.manage_booking),
    path('coach/timetable/events/book', coach_timetable_book_event, name='coach-timetable-event-book'),
    path('coach/timetable/events/schedule', coach_timetable_schedule_event, name='coach-timetable-event-schedule'),
    path('coach/timetable/events/action', coach_timetable_event_action, name='coach-timetable-event-action'),
    path('coach/timetable/events/<str:event_key>/reminder', coach_meeting_reminder, name='coach-meeting-reminder'),
    path('coach/timetable/events/<str:event_key>/artifacts', coach_timetable_event_artifacts, name='coach-timetable-event-artifacts'),
    path('coach/review-attendance/<str:event_key>/links', review_attendance_links, name='coach-review-attendance-links'),
    path('coach/timetable/events/<str:event_key>/artifacts/<str:artifact_type>/<str:artifact_id>/content', coach_timetable_event_artifact_content, name='coach-timetable-event-artifact-content'),
    path('coach/timetable/events/<str:event_key>/summary', coach_timetable_event_summary, name='coach-timetable-event-summary'),
    # Curriculum-driven Review instances: opening a scheduled MCM/Progress
    # Review, saving its answers, signing and completing it -- the question
    # set/signature rules were resolved by Curriculum, not hard-coded here.
    path('coach/reviews/open', coach_review_instance_for_event, name='coach-review-instance-open'),
    path('coach/reviews/availability', coach_review_availability, name='coach-review-availability'),
    path('coach/reviews/outlook-reconcile', coach_review_outlook_reconcile,
         name='coach-review-outlook-reconcile'),
    path('coach/reviews/learners/<int:learner_id>/aptem-reconciliation-preview',
         coach_aptem_review_reconciliation_preview, name='coach-aptem-review-reconciliation-preview'),
    # Learner-specific additional Reviews (coach "Create session" -> Review):
    # one canonical occurrence for ONE learner, never a standalone calendar
    # row and never a new programme-wide template. Declared before the
    # generic <str:instance_id> route below so 'learner-additions' is never
    # swallowed as an instance id.
    path(
        'coach/reviews/learner-additions/templates',
        coach_review_learner_addition_templates,
        name='coach-review-learner-addition-templates',
    ),
    path('coach/reviews/learner-additions', coach_review_learner_additions_create, name='coach-review-learner-additions-create'),
    path('coach/reviews/<str:instance_id>', coach_review_instance_detail, name='coach-review-instance-detail'),
    path('coach/reviews/<str:instance_id>/initialize', coach_review_instance_initialize, name='coach-review-instance-initialize'),
    path('coach/reviews/<str:instance_id>/adopt-booking', coach_review_instance_adopt_booking, name='coach-review-instance-adopt-booking'),
    path('coach/reviews/<str:instance_id>/book', coach_review_instance_book, name='coach-review-instance-book'),
    path('coach/reviews/<str:review_id>/next-mcm', next_mcm_selection, name='coach-review-next-mcm'),
    path('coach/reviews/<str:instance_id>/local-status', coach_review_instance_local_status, name='coach-review-instance-local-status'),
    path('coach/reviews/<str:instance_id>/previous', coach_review_instance_previous, name='coach-review-instance-previous'),
    path('coach/reviews/<str:instance_id>/previous/transcript-pdf', previous_review_transcript_pdf,
         name='coach-previous-review-transcript-pdf'),
    path('coach/reviews/<str:instance_id>/answers', coach_review_instance_answers, name='coach-review-instance-answers'),
    path('coach/reviews/<str:instance_id>/meeting-summary', coach_review_instance_meeting_summary, name='coach-review-instance-meeting-summary'),
    path('coach/reviews/<str:instance_id>/automatic-session', coach_automatic_review_session, name='coach-automatic-review-session'),
    path('coach/reviews/<str:instance_id>/complete', coach_review_instance_complete, name='coach-review-instance-complete'),
    # Reopens a completed/awaiting-signature review for correction. Clears every
    # signature already collected -- see reopen_review_instance_for_editing.
    path('coach/reviews/<str:instance_id>/reopen', coach_review_instance_reopen, name='coach-review-instance-reopen'),
    # Progress Review only: freeze this instance's learner-progress figures.
    # An explicit coach action -- no other route ever recalculates them.
    path('coach/reviews/<str:instance_id>/progress', coach_review_instance_progress, name='coach-review-instance-progress'),
    path(
        'coach/reviews/<str:instance_id>/mark-in-progress',
        coach_review_instance_mark_in_progress_manually,
        name='coach-review-instance-mark-in-progress',
    ),
    path('coach/reviews/<str:instance_id>/signatures', coach_review_instance_signature, name='coach-review-instance-signature'),
    path('coach/reviews/<str:instance_id>/pdf', coach_mcm_pdf, name='coach-mcm-pdf'),
]
