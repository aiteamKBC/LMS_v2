"""Shape plan group and learner-plan rows for the UI; no I/O.

Moved from manual_audit_api/plan_views.py unchanged.
"""

def _group_payload(row):
    return {
        "id": row[0],
        "name": row[1],
        "kind": row[2],
        "programme_id": row[3],
        "programme_name": row[4],
        "status": row[5],
        "start_month": row[6],
        "created_by": row[7],
        "created_at": row[8].isoformat() if row[8] else None,
        "updated_by": row[9],
        "updated_at": row[10].isoformat() if row[10] else None,
        "aptem_group": row[11] if len(row) > 11 else None,
    }


def _learner_plan_payload(row):
    (plan_id, name, programme_name, aptem_group, status, created_at, updated_at,
     aptem_id, learner_name, learner_email, month_count, activity_count) = row
    return {
        "id": plan_id,
        "name": name,
        "aptem_id": aptem_id,
        "learner_name": learner_name or name,
        "learner_email": learner_email,
        "programme_name": programme_name,
        "aptem_group": aptem_group,
        "status": status,
        "created_at": created_at.isoformat() if created_at else None,
        "updated_at": updated_at.isoformat() if updated_at else None,
        "month_count": month_count,
        "activity_count": activity_count,
    }
