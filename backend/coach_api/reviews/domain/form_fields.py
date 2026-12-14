"""Question ids of the Progress Review and Monthly Coaching forms: which are required, rated, yes/no or agreement answers. Pure data."""


PROGRESS_REVIEW_RESPONSE_IDS = {
    "attendance_issues",
    "workplace_training_since_review",
    "ksb_learning_activities",
    "evidence_timely",
    "other_progress_issues",
    "other_progress_issues_detail",
    "learner_attitude_pride_rating",
    "learner_collaboration_rating",
    "learner_time_management_rating",
    "learner_respect_empathy_rating",
    "learner_english_confidence_rating",
    "learner_maths_confidence_rating",
    "learner_wider_skills_rating",
    "learner_workplace_behaviours_rating",
    "learner_provider_safeguarding_confidence_rating",
    "learner_employer_safeguarding_confidence_rating",
    "learner_provider_support_rating",
    "learner_manager_support_rating",
    "learner_additional_comments",
    "manager_learning_application_rating",
    "manager_wider_skills_rating",
    "manager_workplace_behaviours_rating",
    "manager_valued_application",
    "manager_progress_summary",
    "tutor_learning_attitude_rating",
    "tutor_time_management_rating",
    "tutor_respect_empathy_rating",
    "tutor_english_maths_rating",
    "tutor_workplace_behaviours_rating",
    "tutor_strengths",
    "tutor_progress_summary",
    "safeguarding_understood",
    "prevent_understood",
    "safeguarding_reporting_understood",
    "safeguarding_reporting_process",
    "safeguarding_concerns",
    "safeguarding_concerns_detail",
    "key_theme",
    "key_theme_other",
    "key_theme_comments",
    "additional_learning_support",
    "additional_learning_support_detail",
    "health_adjustments",
    "health_adjustments_detail",
    "other_support_circumstances",
    "other_support_detail",
    "previous_targets_achieved",
    "previous_targets_detail",
    "targets_actions",
    "action_owners_dates",
    "rag_status",
    "rag_reason",
}


PROGRESS_REVIEW_OPTIONAL_RESPONSE_IDS = {
    "other_progress_issues_detail",
    "learner_additional_comments",
    "safeguarding_concerns_detail",
    "key_theme_other",
    "additional_learning_support_detail",
    "health_adjustments_detail",
    "other_support_detail",
    "previous_targets_detail",
}


PROGRESS_REVIEW_REQUIRED_RESPONSE_IDS = (
    PROGRESS_REVIEW_RESPONSE_IDS - PROGRESS_REVIEW_OPTIONAL_RESPONSE_IDS
)


PROGRESS_REVIEW_RATING_RESPONSE_IDS = {
    response_id
    for response_id in PROGRESS_REVIEW_RESPONSE_IDS
    if response_id.endswith("_rating")
}


PROGRESS_REVIEW_YES_NO_RESPONSE_IDS = {
    "attendance_issues",
    "workplace_training_since_review",
    "ksb_learning_activities",
    "evidence_timely",
    "other_progress_issues",
    "safeguarding_understood",
    "prevent_understood",
    "safeguarding_reporting_understood",
    "safeguarding_concerns",
    "additional_learning_support",
    "health_adjustments",
    "other_support_circumstances",
    "previous_targets_achieved",
}


PROGRESS_REVIEW_KEY_THEMES = {
    "Health & Safety",
    "Prevent",
    "British Values",
    "Equality, Diversity & Inclusion",
    "Online Safety",
    "Wellbeing",
    "Other",
}


MONTHLY_COACHING_RESPONSE_IDS = {
    "mcm_previous_meeting",
    "mcm_previous_summary",
    "mcm_presentation_summary",
    "mcm_knowledge_reflection",
    "mcm_skills_reflection",
    "mcm_behaviour_reflection",
    "mcm_behaviour_next_step",
    "mcm_next_month_focus",
    "mcm_expected_evidence",
    "mcm_learning_resources",
    "mcm_resources_read",
    "mcm_paid_hours_confirmed",
    "mcm_workload_manageable",
    "mcm_wellbeing_impact",
    "mcm_wellbeing_outcome",
    "mcm_safeguarding_contact_confidence",
    "mcm_wellbeing_support_confidence",
    "mcm_safe_and_respected",
    "mcm_online_safety_prevent",
    "mcm_raise_concerns_confidence",
    "mcm_provider_safeguarding_confidence",
    "mcm_learner_feedback",
    "mcm_curriculum_planned",
    "mcm_teaching_well_delivered",
    "mcm_resources_accessible",
    "mcm_assessment_feedback_helpful",
    "mcm_tutor_support",
    "mcm_overall_learning_progress",
    "mcm_next_meeting_booked",
    "mcm_next_meeting_date",
    "mcm_meeting_summary",
    "mcm_meeting_notes",
    "mcm_outcome",
}


MONTHLY_COACHING_REQUIRED_RESPONSE_IDS = (
    MONTHLY_COACHING_RESPONSE_IDS - {"mcm_meeting_notes"}
)


MONTHLY_COACHING_YES_NO_RESPONSE_IDS = {
    "mcm_paid_hours_confirmed",
    "mcm_next_meeting_booked",
}


MONTHLY_COACHING_AGREEMENT_RESPONSE_IDS = {
    "mcm_workload_manageable",
    "mcm_wellbeing_impact",
    "mcm_safeguarding_contact_confidence",
    "mcm_wellbeing_support_confidence",
    "mcm_safe_and_respected",
    "mcm_online_safety_prevent",
    "mcm_raise_concerns_confidence",
    "mcm_provider_safeguarding_confidence",
    "mcm_curriculum_planned",
    "mcm_teaching_well_delivered",
    "mcm_resources_accessible",
    "mcm_assessment_feedback_helpful",
    "mcm_tutor_support",
    "mcm_overall_learning_progress",
}
