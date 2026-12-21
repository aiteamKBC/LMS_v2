"""Write one learner's progress on a plan activity.

Moved from manual_audit_api/plan_views.py unchanged.
"""

def _upsert_progress(cur, aptem_id, activity_key, group_id, patch, actor):
    columns = list(patch.keys())
    insert_cols = ["aptem_id", "activity_key", "group_id", *columns, "updated_by"]
    placeholders = ", ".join(["%s"] * len(insert_cols))
    conflict_updates = ", ".join(
        [f"{col} = excluded.{col}" for col in columns] + ["updated_by = excluded.updated_by", "updated_at = now()"]
    )
    values = [aptem_id, activity_key, group_id, *[patch[col] for col in columns], actor]
    cur.execute(
        f'insert into "Manual_audit".plan_learner_progress ({", ".join(insert_cols)}) '
        f'values ({placeholders}) '
        f'on conflict (aptem_id, activity_key) do update set {conflict_updates}',
        values,
    )
