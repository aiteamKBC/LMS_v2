"""Assemble saved attendance through explicit read capabilities.

The API supplies the concrete reader module. Tests can supply plain functions;
this orchestration imports no Django, ORM, SQL, settings or provider code.
"""
from curriculum_api.attendance.domain.live_register import select_month_sessions


def day_records(session_date, module_catalogue_id, *, reader):
    database = reader.database()
    sessions = reader.day_sessions(database, module_catalogue_id)
    if not sessions:
        return {"records": []}
    module_by_live_session = {
        session["id"]: session["module_catalogue_id"]
        for session in sessions
        if session.get("module_catalogue_id")
    }
    occurrences = reader.day_occurrences(database, module_by_live_session)
    occurrence_ids = [
        occurrence["id"] for occurrence in occurrences
        if reader.local_date(occurrence.get("scheduled_start")) == session_date
    ]
    if not occurrence_ids:
        return {"records": []}
    register_rows = reader.register_rows(database, occurrence_ids, set(module_by_live_session.values()))
    aptem_by_profile = reader.aptem_ids_by_profile({row["learner_profile_id"] for row in register_rows})
    covered, guests = reader.saved_parallel_links(register_rows, database=database)
    records = [
        {
            "recordKey": f"live:{row['id']}",
            "learnerId": aptem_by_profile[row["learner_profile_id"]],
            "moduleCatalogueId": row["module_catalogue_id"],
            "occurrenceId": row["occurrence_id"],
            "attendance": row["attendance_status"],
            **covered.get((row["learner_profile_id"], str(row["occurrence_id"]), str(row["module_catalogue_id"])), {}),
            **guests.get((row["learner_profile_id"], str(row["occurrence_id"]), str(row["module_catalogue_id"])), {}),
        }
        for row in register_rows
        if row["learner_profile_id"] in aptem_by_profile
    ]
    return {"records": reader.apply_recorded_outcomes(records)}


def month_records(first, following, module_catalogue_id, group_id, module_catalogue_ids, *, reader):
    database = reader.database()
    if module_catalogue_id:
        requested_module_ids = [module_catalogue_id]
    else:
        requested_module_ids = list(module_catalogue_ids)
        group_module_ids = reader.group_module_ids(database, group_id) if group_id else []
        # Preserve resolved frontend memberships alongside authoritative group rows.
        requested_module_ids = list(dict.fromkeys(requested_module_ids + group_module_ids))
    if not requested_module_ids:
        return {"occurrences": [], "records": []}
    sessions = reader.month_sessions(database, requested_module_ids)
    if not sessions:
        return {"occurrences": [], "records": []}
    sessions = select_month_sessions(sessions, module_catalogue_id)
    session_by_id = {session["id"]: session for session in sessions}
    occurrences = reader.month_occurrences(database, list(session_by_id), first, following)
    occurrences.sort(key=lambda row: (row["scheduled_start"], row["session_number"], row["id"]))
    occurrence_ids = [row["id"] for row in occurrences]
    register_rows = reader.register_rows(
        database, occurrence_ids, {session['module_catalogue_id'] for session in sessions},
    ) if occurrence_ids else []
    aptem_by_profile = reader.aptem_ids_by_profile({row["learner_profile_id"] for row in register_rows})
    covered, guests = reader.saved_parallel_links(register_rows, database=database)
    payload = {
        "occurrences": [
            {
                "id": row["id"],
                "date": reader.local_date(row["scheduled_start"]).isoformat(),
                "sessionNumber": row["session_number"],
                "moduleCatalogueId": session_by_id[row["live_session_id"]]["module_catalogue_id"],
                "moduleTitle": session_by_id[row["live_session_id"]]["module_title"] or "",
            }
            for row in occurrences
        ],
        "records": [
            {
                "recordKey": f"live:{row['id']}",
                "occurrenceId": row["occurrence_id"],
                "moduleCatalogueId": row["module_catalogue_id"],
                "learnerId": aptem_by_profile[row["learner_profile_id"]],
                "attendance": row["attendance_status"],
                **covered.get((row["learner_profile_id"], str(row["occurrence_id"]), str(row["module_catalogue_id"])), {}),
                **guests.get((row["learner_profile_id"], str(row["occurrence_id"]), str(row["module_catalogue_id"])), {}),
            }
            for row in register_rows
            if row["learner_profile_id"] in aptem_by_profile
        ],
    }
    payload['records'] = reader.apply_recorded_outcomes(payload['records'])
    return payload
