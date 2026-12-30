"""Read the authoritative learner fields that Deep Dive responses lay over workbook rows."""
from django.db import DatabaseError
from qms_api.deep_dive.domain.record_fields import _metric_text, _text
from qms_api.deep_dive.domain.review_calendar import _merge_review_calendar
from qms_api.deep_dive.infrastructure.ilr_reads import _ilr_postcodes_for_learners


def _lms_summary_context(learner_ids):
    """Fields needed by the Deep Dive table, without detail-only source reads."""
    ids = {int(value) for value in learner_ids if value is not None}
    if not ids:
        return {}
    from learner_api.models import EnrolmentUser

    learners = list(EnrolmentUser.all_learners.filter(id__in=ids).only(
        "id", "username", "email", "programme_status",
        "learner_type", "reference_number", "coach_name", "coach_email",
        "learner_start_date", "learner_end_date", "start_date", "end_date",
        "apprenticeship_end_date",
    ))
    # The Deep Dive table is ordered by the same ILR postcode used by the
    # monthly postcode-area sync. Resolve these in bulk so the summary list
    # does not make one contact query per learner.
    postcodes = _ilr_postcodes_for_learners(learners)
    return {
        str(learner.id): {
            "fullName": _text(learner.username),
            "email": _text(learner.email),
            "programmeStatus": _text(learner.programme_status),
            "programme": _text(learner.programme),
            "cohort": _text(learner.cohort),
            "learnerType": _text(learner.learner_type),
            "reference": _text(learner.reference_number),
            "coachName": _text(learner.coach_name),
            "coachEmail": _text(learner.coach_email),
            "learnerStartDate": _text(learner.learner_start_date),
            "learnerEndDate": _text(learner.learner_end_date),
            "startDate": _text(learner.start_date),
            "endDate": _text(learner.end_date),
            "apprenticeshipEndDate": _text(learner.apprenticeship_end_date),
            "postcode": postcodes.get(learner.id, ""),
        }
        for learner in learners
    }


def _lms_context(learner_ids, *, include_review_calendar=False):
    """Read the authoritative learner fields for the current QMS response.

    Deep Dive rows keep workbook/planning fields locally, but identity and
    programme status belong to enrolment.Created_users.  Resolve the linked
    rows in one bounded query so the UI never has to infer a status from a
    missing workbook field.
    """
    ids = {int(value) for value in learner_ids if value is not None}
    if not ids:
        return {}
    try:
        from learner_api.models import EnrolmentUser, LearnerProfile

        learners = list(EnrolmentUser.all_learners.filter(id__in=ids).only(
            "id", "username", "email", "programme_status",
            "learner_type", "reference_number", "coach_name", "coach_email", "aptem_id",
            "learner_start_date", "learner_end_date", "start_date", "end_date",
            "apprenticeship_end_date",
        ))
    except (DatabaseError, LookupError, TypeError, ValueError):
        return {}
    try:
        profiles = list(LearnerProfile.objects.filter(enrolment_id__in=ids).only(
            "enrolment_id", "gateway_review_date", "enter_epa", "alert_notify_for_epa", "cohort_id",
        ))
    except (DatabaseError, LookupError, TypeError, ValueError):
        profiles = []
    profiles_by_learner_id = {profile.enrolment_id: profile for profile in profiles}

    # A learner's end dates have historically been mirrored into more than one
    # read-only source.  Use the live enrolment value first, then the imported
    # Aptem end-date/contract mirrors.  This is intentionally a read-only
    # fallback: it must not copy a deleted cohort or manufacture gateway/EPA
    # dates from a duration calculation.
    end_dates_by_aptem_id = {}
    contract_end_dates_by_aptem_id = {}
    aptem_ids = {_text(getattr(learner, "aptem_id", ""), 64) for learner in learners}
    aptem_ids.discard("")
    numeric_aptem_ids = [value for value in aptem_ids if value.isdigit()]
    if numeric_aptem_ids:
        try:
            from django.db import connections

            placeholders = ", ".join(["%s"] * len(numeric_aptem_ids))
            with connections["default"].cursor() as cursor:
                cursor.execute(
                    f"SELECT learner_id, actual_end_date "
                    f"FROM fetching_evidence.learner_end_dates "
                    f"WHERE learner_id IN ({placeholders}) AND actual_end_date IS NOT NULL",
                    [int(value) for value in numeric_aptem_ids],
                )
                end_dates_by_aptem_id = {
                    str(learner_id): _text(actual_end_date)
                    for learner_id, actual_end_date in cursor.fetchall()
                }
                cursor.execute(
                    f"SELECT learner_id, planned_end_date::date "
                    f"FROM fetching_evidence.aptem_cv_contracts_probe "
                    f"WHERE learner_id IN ({placeholders}) AND planned_end_date IS NOT NULL "
                    f"ORDER BY planned_end_date DESC",
                    [int(value) for value in numeric_aptem_ids],
                )
                for learner_id, planned_end_date in cursor.fetchall():
                    contract_end_dates_by_aptem_id.setdefault(str(learner_id), _text(planned_end_date))
        except (DatabaseError, LookupError, TypeError, ValueError):
            end_dates_by_aptem_id = {}
            contract_end_dates_by_aptem_id = {}

    # Some older enrolment records store EPA planning as JSON on the signed
    # training-plan/written-agreement rows.  Read only explicit dates when the
    # rows are linked to this learner; do not infer them from an end date.
    plan_dates_by_learner_id = {}
    try:
        from django.db import connections

        placeholders = ", ".join(["%s"] * len(ids))
        with connections["default"].cursor() as cursor:
            cursor.execute(
                f"SELECT \"Learner_id\", \"Epa\" FROM enrolment.\"Training_Plan_Documents\" "
                f"WHERE \"Learner_id\" IN ({placeholders}) AND \"Epa\" IS NOT NULL",
                list(ids),
            )
            rows = cursor.fetchall()
            cursor.execute(
                f"SELECT \"Learner_id\", \"Epa\" FROM enrolment.\"Written_Agreements\" "
                f"WHERE \"Learner_id\" IN ({placeholders}) AND \"Epa\" IS NOT NULL",
                list(ids),
            )
            rows.extend(cursor.fetchall())
        for learner_id, epa in rows:
            if not isinstance(epa, dict):
                continue
            entry = plan_dates_by_learner_id.setdefault(str(learner_id), {})
            for key, target in (
                ("gatewayReviewDate", "plannedGatewayDate"),
                ("gateway_review_date", "plannedGatewayDate"),
                ("epaPeriodFrom", "plannedEpaDate"),
                ("epa_period_from", "plannedEpaDate"),
            ):
                if not entry.get(target) and _text(epa.get(key)):
                    entry[target] = _text(epa.get(key))
    except (DatabaseError, LookupError, TypeError, ValueError):
        plan_dates_by_learner_id = {}

    operational_by_aptem_id = {}
    if numeric_aptem_ids:
        try:
            from django.db import connections

            numeric_placeholders = ", ".join(["%s"] * len(numeric_aptem_ids))
            text_placeholders = ", ".join(["%s"] * len(numeric_aptem_ids))

            def fetch_rows(schema, table, key_column, params, selected_columns=None):
                selection = (
                    ", ".join('"' + column.replace('"', '""').replace('%', '%%') + '"' for column in selected_columns)
                    if selected_columns else "*"
                )
                with connections["default"].cursor() as cursor:
                    cursor.execute(
                        f'SELECT {selection} FROM "{schema}"."{table}" '
                        f'WHERE "{key_column}" IN ({numeric_placeholders if key_column == "ID" else text_placeholders})',
                        params,
                    )
                    columns = [column.name for column in cursor.description]
                    return [dict(zip(columns, row)) for row in cursor.fetchall()]

            mcr_rows = fetch_rows("LMS", "MCR", "ID", numeric_aptem_ids)
            pr_rows = fetch_rows("LMS", "PR", "ID", numeric_aptem_ids)
            aptem_rows = fetch_rows("LMS", "Aptem_users", "ID", numeric_aptem_ids, (
                "ID", "Planned", "Exepected", "Completed", "TargetComp%", "CompletedComp%",
                "ProgressVariance", "Progress-Hours", "Coach-RAG", "OTJHoursStatus",
                "TotalTargetKSB", "TotalCompletedKSB", "KSBStatus", "Disability",
            ))
            inclusion_rows = fetch_rows("kbc_quality_reporting", "inclusion_learners", "learner_id", [str(value) for value in numeric_aptem_ids])
            with connections["default"].cursor() as cursor:
                cursor.execute(
                    f"SELECT learner_id, count(*) FROM fetching_evidence.aptem_plr_probe "
                    f"WHERE learner_id IN ({numeric_placeholders}) GROUP BY learner_id",
                    numeric_aptem_ids,
                )
                plr_counts = {str(learner_id): count for learner_id, count in cursor.fetchall()}

            def review_items(row, date_prefix, status_prefix, count):
                items = []
                for number in range(1, count + 1):
                    date_value = _metric_text(row.get(f"{date_prefix}{number}"))
                    status_value = _metric_text(row.get(f"{status_prefix}{number}"))
                    if date_value or status_value:
                        items.append({"number": number, "date": date_value, "status": status_value})
                return items

            for row in mcr_rows:
                key = str(row.get("ID"))
                operational_by_aptem_id.setdefault(key, {})["mcm"] = {
                    "last": _metric_text(row.get("Last MCM")),
                    "next": _metric_text(row.get("Next MCM")),
                    "lastCompleted": _metric_text(row.get("Last Actually Completed MCM")),
                    "dates": review_items(row, "MCM", "Status", 22),
                }
            for row in pr_rows:
                key = str(row.get("ID"))
                operational_by_aptem_id.setdefault(key, {})["pr"] = {
                    "last": _metric_text(row.get("Last Progress Review")),
                    "next": _metric_text(row.get("Next Review (Status)")),
                    "lastCompleted": _metric_text(row.get("Last Actually Completed PR")),
                    "dates": review_items(row, "Review Planned Date", "Review Status", 16),
                }
            for row in aptem_rows:
                key = str(row.get("ID"))
                operational_by_aptem_id.setdefault(key, {})["progress"] = {
                    "otjhPlanned": _metric_text(row.get("Planned")),
                    "otjhExpected": _metric_text(row.get("Exepected")),
                    "otjhActual": _metric_text(row.get("Completed")),
                    "expectedProgression": _metric_text(row.get("TargetComp%")),
                    "actualProgression": _metric_text(row.get("CompletedComp%")),
                    "progressVariance": _metric_text(row.get("ProgressVariance")),
                    "progressHours": _metric_text(row.get("Progress-Hours")),
                    "riskRating": _metric_text(row.get("Coach-RAG")),
                    "otjhStatus": _metric_text(row.get("OTJHoursStatus")),
                    "ksbTarget": _metric_text(row.get("TotalTargetKSB")),
                    "ksbCompleted": _metric_text(row.get("TotalCompletedKSB")),
                    "ksbStatus": _metric_text(row.get("KSBStatus")),
                    "disability": _metric_text(row.get("Disability")),
                }
            for row in inclusion_rows:
                key = str(row.get("learner_id"))
                operational_by_aptem_id.setdefault(key, {})["inclusion"] = {
                    "lldd": _metric_text(row.get("lldd")),
                    "llddCategories": row.get("lldd_categories") if isinstance(row.get("lldd_categories"), list) else [],
                    "demographicsMatched": row.get("demographics_matched"),
                    "otjStatus": _metric_text(row.get("otj_status")),
                    "otjCompleted": _metric_text(row.get("otj_completed")),
                    "otjExpected": _metric_text(row.get("otj_expected")),
                    "ksbCompleted": _metric_text(row.get("ksb_completed")),
                    "ksbTarget": _metric_text(row.get("ksb_target")),
                    "latestMonthly": _metric_text(row.get("latest_monthly")),
                    "latestReview": _metric_text(row.get("latest_review")),
                }
            for learner_id, count in plr_counts.items():
                operational_by_aptem_id.setdefault(learner_id, {})["plr"] = {"records": count}
        except (DatabaseError, LookupError, TypeError, ValueError):
            operational_by_aptem_id = {}

    bil_by_aptem_id = {}
    if numeric_aptem_ids:
        try:
            placeholders = ", ".join(["%s"] * len(numeric_aptem_ids))
            with connections["default"].cursor() as cursor:
                cursor.execute(
                    f'SELECT DISTINCT ON (learner_id) learner_id, '
                    f'"Break in learning" ->> \'has_break_in_learning\' '
                    f'FROM fetching_evidence.aptem_cv_contracts_probe '
                    f'WHERE learner_id IN ({placeholders}) '
                    f'ORDER BY learner_id, fetched_at DESC NULLS LAST, id DESC',
                    [int(value) for value in numeric_aptem_ids],
                )
                bil_by_aptem_id = {
                    str(learner_id): flag == "true"
                    for learner_id, flag in cursor.fetchall()
                    if flag in {"true", "false"}
                }
        except (DatabaseError, LookupError, TypeError, ValueError):
            bil_by_aptem_id = {}

    # These are source columns in Created_users rather than learner-profile
    # fields. Keep them as optional operational context so the detail view can
    # show the real exemption/declaration values when the sheet supplied them.
    source_flags_by_learner_id = {}
    try:
        from django.db import connections

        placeholders = ", ".join(["%s"] * len(ids))
        with connections["default"].cursor() as cursor:
            cursor.execute(
                f'SELECT id, "Declarations_/_consents", "English_Exemption_from_Functional_Skills", '
                f'"Maths_Exemption_from_Functional_Skills", "ICT_Exemption_from_Functional_Skills" '
                f'FROM enrolment."Created_users" WHERE id IN ({placeholders})',
                list(ids),
            )
            for learner_id, declarations, english, maths, ict in cursor.fetchall():
                source_flags_by_learner_id[str(learner_id)] = {
                    "declarations": declarations,
                    "functionalSkillsExemptions": {"english": english, "maths": maths, "ict": ict},
                }
    except (DatabaseError, LookupError, TypeError, ValueError):
        source_flags_by_learner_id = {}
    cohort_dates = {}
    cohort_ids = {profile.cohort_id for profile in profiles if _text(profile.cohort_id)}
    if cohort_ids:
        try:
            from django.db import connections

            placeholders = ", ".join(["%s"] * len(cohort_ids))
            with connections["default"].cursor() as cursor:
                cursor.execute(
                    f"SELECT cohort_id, apprenticeship_end_date, apprenticeship_end_override "
                    f"FROM curriculum.cohorts WHERE cohort_id IN ({placeholders}) "
                    f"AND lower(btrim(coalesce(status, ''))) <> 'inactive'",
                    list(cohort_ids),
                )
                cohort_dates = {
                    str(cohort_id): {
                        "apprenticeshipEndDate": _text(apprenticeship_end_override or apprenticeship_end_date),
                    }
                    for cohort_id, apprenticeship_end_date, apprenticeship_end_override in cursor.fetchall()
                }
        except (DatabaseError, LookupError, TypeError, ValueError):
            cohort_dates = {}

    def value(learner, field):
        return _text(getattr(learner, field, ""))

    def profile_value(learner, field):
        return _text(getattr(profiles_by_learner_id.get(learner.id), field, ""))

    def cohort_value(learner, field):
        profile = profiles_by_learner_id.get(learner.id)
        return _text((cohort_dates.get(_text(getattr(profile, "cohort_id", ""))) or {}).get(field, ""))

    def imported_end_date(learner):
        aptem_id = _text(getattr(learner, "aptem_id", ""), 64)
        return end_dates_by_aptem_id.get(aptem_id) or contract_end_dates_by_aptem_id.get(aptem_id, "")

    def plan_date(learner, field):
        return _text((plan_dates_by_learner_id.get(str(learner.id)) or {}).get(field, ""))

    def operational_value(learner):
        operational = {
            **(operational_by_aptem_id.get(_text(getattr(learner, "aptem_id", ""), 64)) or {}),
            **(source_flags_by_learner_id.get(str(learner.id)) or {}),
            "compliance": {"bilRecord": bil_by_aptem_id.get(_text(getattr(learner, "aptem_id", ""), 64))},
        }
        if include_review_calendar:
            from learner_api.calendar import coaching_events_for_learner

            # The detail endpoint has one learner. The calendar owns the stable
            # Aptem-review-to-LMS-booking link and native review reconciliation.
            try:
                profile = LearnerProfile.objects.filter(enrolment_id=learner.id).first()
                events = coaching_events_for_learner(
                    EnrolmentUser.all_learners.get(pk=learner.pk), profile,
                    only_sources={"mcr", "progress-review"},
                    dates_only=True, include_unlinked_bookings=True,
                )
            except DatabaseError:
                operational["meetingsUnavailable"] = True
            else:
                operational = _merge_review_calendar(operational, events)
        return operational

    return {
        str(learner.id): {
            "fullName": value(learner, "username"),
            "email": value(learner, "email"),
            "programmeStatus": value(learner, "programme_status"),
            "programme": value(learner, "programme"),
            "cohort": value(learner, "cohort"),
            "learnerType": value(learner, "learner_type"),
            "reference": value(learner, "reference_number"),
            "coachName": value(learner, "coach_name"),
            "coachEmail": value(learner, "coach_email"),
            "learnerStartDate": value(learner, "learner_start_date"),
            "learnerEndDate": value(learner, "learner_end_date"),
            "startDate": value(learner, "start_date"),
            "endDate": value(learner, "end_date") or value(learner, "apprenticeship_end_date") or imported_end_date(learner),
            "apprenticeshipEndDate": (
                value(learner, "apprenticeship_end_date")
                or cohort_value(learner, "apprenticeshipEndDate")
                or imported_end_date(learner)
            ),
            "plannedGatewayDate": profile_value(learner, "gateway_review_date") or plan_date(learner, "plannedGatewayDate"),
            "plannedEpaDate": profile_value(learner, "enter_epa") or plan_date(learner, "plannedEpaDate"),
            "operational": operational_value(learner),
        }
        for learner in learners
    }


def _reviewer_names(records):
    emails = {
        _text(record.reviewed_by, 255).casefold()
        for record in records
        if "@" in _text(record.reviewed_by, 255)
    }
    if not emails:
        return {}
    try:
        from login.models import LoginAccount

        return {
            str(email).casefold(): _text(display_name, 255)
            for email, display_name in LoginAccount.objects.filter(email__in=emails).values_list("email", "display_name")
            if _text(display_name, 255)
        }
    except (DatabaseError, LookupError, TypeError, ValueError):
        return {}
