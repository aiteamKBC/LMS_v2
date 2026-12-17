"""The pacing inputs behind a coach row's current week and components target.

Learner detail paces a learner from the canonical training plan and the
learner profile's own start date. Coach rows read the same two inputs, so
the caseload card and the learner page agree on where the learner should be:

- plan: the normalized plan already installed on the source row by
  ``install_canonical_training_plan_modules_bulk``; otherwise the profile's
  ``training_plan`` (the normalized tables, prefetched by the caller). The
  retired enrolment ``Training_plan`` JSON is never read.
- start date: ``active_users.pacing_start_date`` on the profile (its
  ``learner_start_date`` when saved, else ``start_date``), not the
  enrolment row's; learner detail paces from the same date.
- inactive content: learner detail builds its weeks and components live from
  Curriculum, which hides inactive ones, so pacing drops the saved plan's
  inactive week/component ids. The ids come from the plan read itself
  (``_canonical_plan_inactive`` on the source, or the profile's prefetched
  curriculum statuses); without them the saved plan is paced unchanged.
- removed videos: learner detail also drops a video left with nothing to
  open; ``install_plan_removed_videos`` marks those ids on the row
  (``_plan_removed_videos``) and pacing drops them too.
"""
from types import SimpleNamespace

from learner_api.active_users import pacing_start_date
from learner_api.learning_plan import (
    canonical_plan_inactive_from_prefetch,
    canonical_plan_without_inactive,
)


def plan_pacing_source(row):
    source = getattr(row, "_caseload_source", None)
    if source is not None and hasattr(source, "_canonical_training_plan"):
        plan = source._canonical_training_plan
        inactive = getattr(source, "_canonical_plan_inactive", None)
        if inactive is None:
            inactive = canonical_plan_inactive_from_prefetch(row)
    else:
        plan = getattr(row, "training_plan", None)
        inactive = canonical_plan_inactive_from_prefetch(row)
    removed = getattr(row, "_plan_removed_videos", None)
    if removed:
        weeks_off, components_off = inactive or (frozenset(), frozenset())
        inactive = (weeks_off, components_off | removed)
    return SimpleNamespace(
        _canonical_training_plan=canonical_plan_without_inactive(plan, inactive),
        start_date=pacing_start_date(row),
    )
