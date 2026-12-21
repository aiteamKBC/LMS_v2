"""Register progress review records for audit.

Moved from system_audit/records.py unchanged.
"""
from system_audit.writes import register


def register_progress_review_records():
    """Progress review pack generation runs.

    ``progress_reviews_api`` generates a 12-week progress-review PPTX pack for
    a learner, tracked as one row per attempt in
    ``"Learner"."progress_review_runs"`` -- ``generation_status`` moves
    pending/running to completed/failed, and ``generated_by`` is the coach or
    admin who triggered it. Recorded here for the same reason a coach meeting
    is: who generated a review pack, when, and whether it succeeded is
    something a reader of the trail asks about a learner's record.

    Two sibling tables are deliberately not registered:

    * ``progress_review_source_snapshots`` -- the full input pack frozen at
      generation time, one row per run. It is never edited after being written,
      so recording it would add one large, unchanging blob to history per run
      for no diff it could ever show.
    * ``progress_review_pptx_files`` -- the generated file's Azure location and
      size. A storage pointer, on the rule this module applies to every one:
      a fact about where to fetch a thing, not a fact about the thing.
    """
    register(
        'progress_review_runs',
        workspace='coach',
        entity_type='progress_review_run',
        label='Progress review pack',
        href='/coach/progress-reviews',
        key='id',
        title='review_number',
        title_fallback='review_date',
        context=('review_date', 'generated_by', 'generation_status'),
        parent='learner_id',
        status='generation_status',
        using='enrolment',
        json_columns={'errors', 'source_warnings'},
        columns=(
            'id', 'learner_kind', 'learner_id', 'review_number', 'review_date',
            'review_period_start', 'review_period_end',
            'action_period_start', 'action_period_end',
            'generation_status', 'errors', 'source_warnings',
            'generated_by', 'generated_at',
        ),
    )
