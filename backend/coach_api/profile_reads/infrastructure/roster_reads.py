"""Every learner with an enrolment id, for the engagement app's roster-wide analytics:
the profiles, their keys alone, and the same profiles in memory-bounded batches.
"""

from coach_api.shared.domain.values import clean_text
from coach_api.shared.infrastructure.databases import get_learner_db_alias
from learner_api.models import LearnerProfile
from learner_api.models import learner_activity_events_relation_exists



def fetch_all_learner_profiles(programme: str | None = None, cohort: str | None = None) -> list[LearnerProfile]:
    """Every learner with a resolved enrolment id, prefetched exactly like
    `fetch_caseload_learner_profiles` but WITHOUT the single-coach filter —
    for the engagement app's roster-wide analytics (attendance-risk /
    learner-engagement pages, the command-centre charts), which need every
    learner, not one coach's caseload.

    `enrolment_id` is the bridge to the engagement points economy's
    `learner_id` (== `Created_users.id` == `account.subject_id`) — see
    `LearnerProfile.enrolment_id` (models.py:500). A profile with no
    enrolment_id can't be attributed to an engagement learner_id, so it's
    excluded here (mirrors the same skip already applied in
    `learner_api.active_users.save_progress_record`'s points-award hook).
    """
    learner_alias = get_learner_db_alias()
    prefetches = [
        "ksb_standard__definitions",
        "plan_modules__weeks__components",
        "progress_entries__ksb_links",
        "progress_entries__quiz_answers__correct_answers",
        "progress_entries__quiz_answers__chosen_answers",
    ]
    if learner_activity_events_relation_exists(learner_alias):
        prefetches.append("activity_events")

    queryset = LearnerProfile.objects.exclude(enrolment_id__isnull=True).prefetch_related(*prefetches)
    # Programme/cohort names are properties of the profile's own placement ids,
    # so match the name in curriculum and filter those id columns.
    from coach_api.caseload_placement import placement_ids_named
    if programme:
        queryset = queryset.filter(programme_id__in=placement_ids_named("programme_id", programme, queryset.db))
    if cohort:
        queryset = queryset.filter(cohort_id__in=placement_ids_named("cohort_id", cohort, queryset.db))
    queryset = queryset.order_by("full_name", "id")

    return [row for row in queryset if clean_text(row.username)]


def _all_learner_profile_prefetches(learner_alias) -> list[str]:
    """The same relations `fetch_all_learner_profiles` prefetches."""
    prefetches = [
        "ksb_standard__definitions",
        "plan_modules__weeks__components",
        "progress_entries__ksb_links",
        "progress_entries__quiz_answers__correct_answers",
        "progress_entries__quiz_answers__chosen_answers",
    ]
    if learner_activity_events_relation_exists(learner_alias):
        prefetches.append("activity_events")
    return prefetches


def all_learner_profile_keys(programme: str | None = None, cohort: str | None = None) -> list[tuple[int, int]]:
    """(profile id, enrolment id) of exactly the learners
    `fetch_all_learner_profiles` returns, in the same order, without loading
    the profiles or anything they prefetch."""
    queryset = LearnerProfile.objects.exclude(enrolment_id__isnull=True)
    # Same placement-id filter as `fetch_all_learner_profiles`: the profile
    # holds programme/cohort ids, not names.
    from coach_api.caseload_placement import placement_ids_named
    if programme:
        queryset = queryset.filter(programme_id__in=placement_ids_named("programme_id", programme, queryset.db))
    if cohort:
        queryset = queryset.filter(cohort_id__in=placement_ids_named("cohort_id", cohort, queryset.db))
    queryset = queryset.order_by("full_name", "id")
    return [
        (int(profile_id), enrolment_id)
        for profile_id, enrolment_id, full_name in queryset.values_list("id", "enrolment_id", "full_name")
        if clean_text(full_name)  # LearnerProfile.username is full_name
    ]


def iter_learner_profile_batches(profile_ids: list[int], batch_size: int = 200):
    """The profiles for `profile_ids`, prefetched like `fetch_all_learner_profiles`,
    in batches of `batch_size`, in the given order. Only one batch (its
    progress history, plan and KSBs) is in memory at a time, so a whole-roster
    read no longer holds every learner's history at once (C8, Dec 2026)."""
    learner_alias = get_learner_db_alias()
    prefetches = _all_learner_profile_prefetches(learner_alias)
    batch_size = max(1, int(batch_size))
    for start in range(0, len(profile_ids), batch_size):
        chunk = profile_ids[start:start + batch_size]
        rows_by_id = {
            int(row.id): row
            for row in LearnerProfile.objects.filter(id__in=chunk).prefetch_related(*prefetches)
        }
        yield [
            rows_by_id[profile_id] for profile_id in chunk
            if profile_id in rows_by_id and clean_text(rows_by_id[profile_id].username)
        ]
