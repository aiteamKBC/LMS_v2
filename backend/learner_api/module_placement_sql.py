"""Studio SQL compatibility with the existing Production training-plan readers.

Assignment ownership is resolved by studio_scope through read_dashboard_weekly,
read_weekly_learning and the effective training plan. This final metadata check
uses the same module visibility rule as those readers; it is not an alternate
assignment source or a Dev schema adapter.
"""


def current_module_sql(alias='m'):
    """Match Production's weekly component and _resolve_from_master predicates.

    Production modules have deletion markers, not Dev's status column.
    A directly deleted module is hidden; a module deleted through its parent
    remains readable for an existing learner assignment, just as in Tab View.
    Do not substitute catalogue availability or infer new assignment rights.
    """
    return f"({alias}.deleted_at IS NULL OR COALESCE({alias}.deleted_via_parent, '') <> '')"
