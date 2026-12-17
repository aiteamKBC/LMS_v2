"""Caseload and learner case-file HTTP endpoints."""

from coach_api.withdrawn_visibility import visible_coach_profiles
from coach_api.auth import authenticated_coach_email
from coach_api.auth import coach_access_required
from coach_api.cache.learners import acquire_caseload_lock
from coach_api.cache.learners import cache_caseload
from coach_api.cache.learners import coach_caseload_cache_key
from coach_api.cache.learners import coach_caseload_lock_key
from coach_api.cache.learners import get_cached_caseload
from coach_api.cache.learners import release_caseload_lock
from coach_api.caseload.api.requests import _case_file_learner_not_found
from coach_api.caseload.api.requests import request_prefers_live_caseload_snapshots
from coach_api.caseload.application.dashboard import dashboard_attendance_rows
from coach_api.caseload.application.dashboard import dashboard_latest_completed_review_dates
from coach_api.caseload.application.dashboard import dashboard_review_history
from coach_api.caseload.application.evidence import fetch_evidence_file_queue
from coach_api.caseload.application.ksb_details import apply_canonical_ksb_evidence
from coach_api.caseload.application.metrics import apply_audit_hour_totals
from coach_api.caseload.application.metrics import apply_canonical_learner_metrics
from coach_api.caseload.application.metrics import apply_otjh_to_date_metrics
from coach_api.caseload.application.metrics import caseload_audit_hour_totals
from coach_api.caseload.application.metrics import caseload_canonical_metrics
from coach_api.caseload.application.metrics import caseload_evidenced_ksb_counts
from coach_api.caseload.application.metrics import caseload_latest_learning_activities
from coach_api.caseload.application.serializers import serialize_case_file_shell
from coach_api.caseload.application.serializers import serialize_caseload_dashboard_learner
from coach_api.caseload.application.serializers import serialize_caseload_learner
from coach_api.caseload.application.serializers import caseload_curriculum_ksbs
from coach_api.caseload.application.otjh import caseload_expected_otjh_batch
from coach_api.caseload.domain.learner_rows import apply_aptem_variance_status
from coach_api.caseload.domain.learner_rows import apply_attendance_summary
from coach_api.caseload.domain.learner_rows import apply_evidenced_ksb_count
from coach_api.caseload.domain.learner_rows import apply_latest_learning_activity
from coach_api.caseload.domain.status import COACH_RAG_LABELS
from coach_api.caseload.infrastructure.aptem_ids import caseload_aptem_ids
from coach_api.caseload.infrastructure.profiles import fetch_case_file_shell
from coach_api.caseload.infrastructure.profiles import fetch_caseload_dashboard_profiles
from coach_api.caseload.infrastructure.profiles import fetch_caseload_learner_profiles
from coach_api.caseload.infrastructure.profiles import fetch_caseload_learner_profiles_by_ids
from coach_api.caseload.infrastructure.profiles import install_caseload_retake_time_choices
from coach_api.directory.infrastructure.staff import coach_staff_display_name
from coach_api.errors import coach_error
from coach_api.models import CoachCalendarEvent
from coach_api.review_categories import imported_review_category
from coach_api.reviews.domain.types import GENERIC_REVIEW_EVENT_TYPE
from coach_api.reviews.domain.types import _latest_completed_review_date
from coach_api.reviews.infrastructure.templates import review_type_fields_by_template
from coach_api.services.learners.context import CaseloadRequestContext
from coach_api.shared.api.requests import parse_json_body
from coach_api.shared.domain.dates import parse_schedule_date
from coach_api.shared.domain.values import clean_text
from coach_api.shared.domain.values import normalize_email
from coach_api.shared.domain.values import to_int
from coach_api.shared.infrastructure.log import logger
from coach_api.shared.infrastructure.perf import _coach_perf
from coach_api.timetable.application.events import build_catchup_calendar_event
from coach_api.timetable.application.events import build_timetable_event_key
from coach_api.timetable.application.events import overlay_calendar_record
from coach_api.timetable.application.live_sessions import collect_live_session_events
from coach_api.timetable.application.review_events import resolve_coach_review_events
from coach_api.timetable.infrastructure.calendar_records import fetch_calendar_event_records
from coach_api.timetable.infrastructure.calendar_records import fetch_standalone_event_records
from coach_api.validation import ObjectValidator
from coach_api.validation import ValidationError
from coach_api.validation import validation_error_response
from concurrent.futures import ThreadPoolExecutor
from django.db import DatabaseError
from django.db import close_old_connections
from django.db.models import Q
from django.db.models.functions import Lower
from django.db.models.functions import Trim
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_GET
from learner_api.models import LearnerProfile
from time import perf_counter
from time import sleep as _sleep
import curriculum_api.review_management.domain.occurrence_identity as review_domain_occurrence_identity


@coach_access_required
@require_GET
def coach_imported_review_history(request):
    """Imported Aptem reviews and their sections for this coach's caseload."""
    owner_email = authenticated_coach_email(request)
    try:
        rows = visible_coach_profiles(fetch_caseload_dashboard_profiles(owner_email))
        history = dashboard_review_history(rows, absent_only=request.GET.get("visibility") == "absent")
    except Exception:
        logger.exception("coach_imported_review_history_failed coach_account_id=%s", owner_email)
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load imported review history.",
            status=503,
        )

    learners = []
    for row in rows:
        learner_history = history.get(int(row.id))
        if not learner_history:
            continue
        learners.append({
            **learner_history,
            "name": clean_text(getattr(row, "username", None)) or "Unknown learner",
            "email": clean_text(getattr(row, "email", None)) or None,
            "learnerType": (
                "commercial"
                if clean_text(getattr(row, "learner_type", None)).casefold() == "commercial"
                else "apprenticeship"
            ),
            "enrolmentId": str(row.enrolment_id) if getattr(row, "enrolment_id", None) else None,
        })
    return JsonResponse({"learners": learners})


@coach_access_required
@require_GET
def coach_learner_case_file(request, learner_id):
    owner_email = authenticated_coach_email(request)
    try:
        profile, source = _case_file_shell_for_request(request, owner_email, learner_id)
    except DatabaseError:
        logger.exception("coach_case_file_shell_failed learner_id=%s", learner_id)
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load learner case file details.",
            status=503,
        )
    if profile is None:
        return JsonResponse({"detail": "Learner not found."}, status=404)
    return JsonResponse(serialize_case_file_shell(profile, source))


def _case_file_shell_for_request(request, owner_email, learner_id):
    context = getattr(request, '_case_file_context', None)
    if context is not None and context.coach == owner_email and context.learner_id == learner_id:
        return context.profile, context.source
    return fetch_case_file_shell(owner_email, learner_id)


def _case_file_owner_name(owner_email, profile):
    return coach_staff_display_name(owner_email) or clean_text(getattr(profile, "coach_name", None)) or "Coach"


def _case_file_review_events(owner_email, profile):
    """Resolve the canonical OLD/NEW stream for exactly one authorized learner."""
    owner_name = _case_file_owner_name(owner_email, profile)
    resolved = resolve_coach_review_events(owner_email, owner_name, [profile])
    events = resolved["events"]
    curriculum_events = [event for event in events if event.get("reviewSource") == "curriculum"]
    aptem_events = [event for event in events if event.get("reviewSource") == "aptem"]
    generated_keys = {event["eventKey"] for event in events}
    from coach_api.review_sources import standalone_review_records
    standalone_records = standalone_review_records(
        fetch_standalone_event_records(owner_email, learner_id=int(profile.id)), [profile],
        resolved["aptemProfileIds"], linked_keys=generated_keys)
    legacy_keys = [
        build_timetable_event_key(
            int(event["learnerId"]), event["source"], event["sequence"], parse_schedule_date(event["targetDate"]),
        )
        for event in curriculum_events
    ]
    legacy_records = fetch_calendar_event_records(owner_email, legacy_keys) if legacy_keys else {}
    stored_records = {record.event_key: record for record in standalone_records}
    stored_records.update(legacy_records)
    curriculum_records = review_domain_occurrence_identity.reconcile_review_event_keys(curriculum_events, list(stored_records.values()))
    curriculum_keys = [event["eventKey"] for event in curriculum_events]
    if curriculum_keys:
        curriculum_records.update(fetch_calendar_event_records(owner_email, curriculum_keys))
    from coach_api.review_sources import enrich_imported_events
    shaped = [overlay_calendar_record(event, curriculum_records.get(event["eventKey"])) for event in curriculum_events]
    shaped.extend(enrich_imported_events(aptem_events))
    review_type_fields = review_type_fields_by_template(getattr(record, "review_template_id", "") for record in standalone_records)
    shaped.extend(
        event for event in (
            build_catchup_calendar_event(record, owner_name=owner_name, learner=profile, review_type_fields=review_type_fields)
            for record in standalone_records
        )
        if clean_text(event.get("source")).lower() in {"mcr", "progress-review", GENERIC_REVIEW_EVENT_TYPE}
    )
    return sorted(shaped, key=lambda event: (event.get("date") or "", event.get("startHour") or 0)), resolved["reviewGenerationIssues"]


def _case_file_next_session(owner_email, profile):
    owner_name = _case_file_owner_name(owner_email, profile)
    learner_scope = {
        "programme": getattr(profile, "programme", None),
        "cohort": getattr(profile, "cohort", None),
        "group": getattr(profile, "group_name", None),
        "programme_id": getattr(profile, "programme_id", None),
        "cohort_id": getattr(profile, "cohort_id", None),
        "group_id": getattr(profile, "group_id", None),
    }
    events = collect_live_session_events(
        owner_email,
        owner_name,
        start_date=timezone.localdate(),
        require_coach_access=False,
        learner_scope=learner_scope,
    )
    valid = [
        {**event, "learnerId": str(profile.id), "enrolmentId": str(profile.enrolment_id) if profile.enrolment_id else None}
        for event in events
        if event.get("status") not in {CoachCalendarEvent.STATUS_CANCELLED, CoachCalendarEvent.STATUS_COMPLETED}
    ]
    valid.sort(key=lambda event: (event.get("date") or "", event.get("startHour") or 0))
    return valid[0] if valid else None


@coach_access_required
@require_GET
def coach_learner_case_file_next_session(request, learner_id):
    owner_email = authenticated_coach_email(request)
    try:
        profile, _source = _case_file_shell_for_request(request, owner_email, learner_id)
        if profile is None:
            return _case_file_learner_not_found()
        event = _case_file_next_session(owner_email, profile)
    except Exception:
        logger.exception("coach_case_file_next_session_failed learner_id=%s", learner_id)
        return coach_error(request, code="database_unavailable", message="Unable to load the learner's next session.", status=503)
    return JsonResponse({"available": True, "event": event, "learnersProcessed": 1})


@coach_access_required
@require_GET
def coach_learner_case_file_reviews(request, learner_id):
    owner_email = authenticated_coach_email(request)
    try:
        profile, _source = _case_file_shell_for_request(request, owner_email, learner_id)
        if profile is None:
            return _case_file_learner_not_found()
        events, issues = _case_file_review_events(owner_email, profile)
    except Exception:
        logger.exception("coach_case_file_reviews_failed learner_id=%s", learner_id)
        return coach_error(request, code="database_unavailable", message="Unable to load learner reviews.", status=503)
    return JsonResponse({"events": events, "reviewGenerationIssues": issues, "learnersProcessed": 1})


@coach_access_required
@require_GET
def coach_caseload(request):
    endpoint_started = perf_counter()
    owner_email = authenticated_coach_email(request)
    refresh_live_snapshots = request_prefers_live_caseload_snapshots(request)
    request_context = CaseloadRequestContext.from_request(request)
    summary_only = request_context.summary_only
    paginated = request_context.paginated
    validator = ObjectValidator(request.GET)
    page = validator.integer("page", default=1, minimum=1)
    requested_page_size = validator.integer("page_size", default=10, minimum=1)
    search = validator.text("search", max_length=200)
    status = validator.text("status", max_length=100)
    cohort = validator.text("cohort", max_length=255)
    group = validator.text("group", max_length=255)
    sort_key = clean_text(request.GET.get("sort") or "name").casefold()
    direction = clean_text(request.GET.get("direction") or "asc").casefold()
    if sort_key not in {"name", "programme", "cohort", "group", "status"}:
        validator.error("sort", "This calculated field cannot be sorted before learner enrichment.")
    if direction not in {"asc", "desc"}:
        validator.error("direction", "Select asc or desc.")
    try:
        validator.check()
    except ValidationError as exc:
        return validation_error_response(exc)
    page_size = min(requested_page_size, 100)
    # Caseload enrichment is expensive and the page may request it again on a
    # refresh/remount.  Keep a short per-coach snapshot for read-only GETs;
    # live snapshot requests explicitly bypass this cache.
    caseload_cache_key = coach_caseload_cache_key(
        owner_email,
        summary_only=summary_only,
        query_string=request_context.query_string,
    )
    if not refresh_live_snapshots:
        cached_caseload = get_cached_caseload(caseload_cache_key)
        if cached_caseload is not None:
            return JsonResponse(cached_caseload)
    # A cold page can span several remote databases. React remounts, retries or
    # two tabs must not run that identical work concurrently and exhaust the
    # per-process pools. The winner fills the ordinary response cache; followers
    # wait only for that same scoped coach/page/filter key.
    caseload_lock_key = coach_caseload_lock_key(caseload_cache_key)
    owns_caseload_lock = True
    if paginated and not refresh_live_snapshots:
        owns_caseload_lock = acquire_caseload_lock(caseload_lock_key)
        if not owns_caseload_lock:
            wait_deadline = perf_counter() + 120
            while perf_counter() < wait_deadline:
                _sleep(0.1)
                cached_caseload = get_cached_caseload(caseload_cache_key)
                if cached_caseload is not None:
                    return JsonResponse(cached_caseload)
                if acquire_caseload_lock(caseload_lock_key):
                    owns_caseload_lock = True
                    break

    try:
        pagination = None
        filter_options = None
        if paginated:
            requested_owner = normalize_email(owner_email)
            queryset = LearnerProfile.objects.annotate(coach_email_key=Lower(Trim("coach_email"))).filter(
                coach_email_key=requested_owner,
            ).exclude(full_name__regex=r"^\s*$").exclude(
                programme_status__iregex=r"^[^a-zA-Z0-9]*withdrawn[^a-zA-Z0-9]*$",
            )
            option_queryset = queryset
            # Programme/cohort/group names are LearnerProfile properties, not
            # columns: read them once from the profiles' own placement ids and
            # expose them as annotations for search, filters and sorting.
            from coach_api.caseload_placement import annotate_placement_labels, filter_options as placement_filter_options, placement_names
            placement = placement_names(option_queryset)
            queryset = annotate_placement_labels(queryset, placement)
            if search:
                queryset = queryset.filter(Q(full_name__icontains=search) | Q(email__icontains=search) | Q(programme_label__icontains=search) | Q(cohort_label__icontains=search) | Q(group_label__icontains=search))
            if status and status.casefold() != "all":
                queryset = queryset.filter(programme_status__iexact=status)
            if cohort and cohort.casefold() != "all":
                queryset = queryset.filter(Q(cohort_id=cohort) | Q(cohort_label__iexact=cohort))
            if group and group.casefold() != "all":
                queryset = queryset.filter(Q(group_id=group) | Q(group_label__iexact=group))
            total = queryset.count()
            sort_fields = {"name": "full_name", "programme": "programme_label", "cohort": "cohort_label", "group": "group_label", "status": "programme_status"}
            primary_sort = sort_fields[sort_key]
            if direction == "desc":
                primary_sort = f"-{primary_sort}"
            offset = (page - 1) * page_size
            profile_ids = list(queryset.order_by(primary_sort, "full_name", "id").values_list("id", flat=True)[offset:offset + page_size])
            rows = fetch_caseload_learner_profiles_by_ids(owner_email, profile_ids)
            learners = [
                apply_otjh_to_date_metrics(serialize_caseload_dashboard_learner(row))
                for row in rows
            ]
            total_pages = (total + page_size - 1) // page_size if total else 0
            pagination = {"page": page, "pageSize": page_size, "total": total, "totalPages": total_pages, "hasNext": page < total_pages, "hasPrevious": page > 1}
            filter_options = {
                "cohort": placement_filter_options(placement, "cohort_id"),
                "group": placement_filter_options(placement, "group_id"),
                "programStatus": [{"value": value, "label": value} for value in option_queryset.exclude(programme_status="").values_list("programme_status", flat=True).distinct().order_by("programme_status") if value],
                "employer": [],
            }
        elif summary_only:
            rows = visible_coach_profiles(fetch_caseload_dashboard_profiles(owner_email))
            learners = [
                apply_otjh_to_date_metrics(serialize_caseload_dashboard_learner(row))
                for row in rows
            ]
        else:
            rows = visible_coach_profiles(fetch_caseload_learner_profiles(owner_email))
            # Programme KSB lists are read once per programme, not twice per
            # learner (58 queries for a 46-learner caseload on Dev).
            ksbs_by_row = caseload_curriculum_ksbs(rows)
            # Expected OTJH per component is read once for the caseload, not
            # once per learner.
            expected_otjh_batch = caseload_expected_otjh_batch(rows)
            # Retake time choices are read once for the caseload, not once
            # per learner inside training_plan_progress.
            install_caseload_retake_time_choices(rows)
            learners = [
                serialize_caseload_learner(
                    row,
                    refresh_live_snapshots=refresh_live_snapshots,
                    curriculum_ksbs=ksbs_by_row.get(id(row)),
                    expected_otjh_batch=expected_otjh_batch,
                )
                for row in rows
            ]
        # These enrichments are independent. Running them serially made the
        # first caseload load wait for every audit/metrics/review query in
        # sequence. Bound the pool because canonical metrics can fan out its
        # own read-only workers.
        def run_optional(fn):
            try:
                return fn(rows)
            except Exception:
                logger.warning("coach_caseload_enrichment_failed", exc_info=True)
                return {}
            finally:
                close_old_connections()

        enrichments = {
            "audit": caseload_audit_hour_totals,
            "canonical": (
                (lambda selected: caseload_canonical_metrics(selected, learner_workspace=True))
                if paginated else caseload_canonical_metrics
            ),
        }
        # Paginated rows use the shared OLD/Aptem vs NEW/Curriculum resolver
        # below. Loading imported Aptem history here as well duplicated review
        # I/O and could not improve the selected source's result.
        if paginated:
            enrichments["latest"] = caseload_latest_learning_activities
        else:
            enrichments["ksb"] = caseload_evidenced_ksb_counts
            # Only the latest completed MCM/PR dates are read from this
            # history, so the captured review form sections are not loaded.
            enrichments["reviews"] = lambda selected: dashboard_review_history(
                selected, current_only=True, include_sections=False,
            )
        with ThreadPoolExecutor(max_workers=min(4, len(enrichments))) as pool:
            futures = {
                name: pool.submit(run_optional, reader)
                for name, reader in enrichments.items()
            }
            enrichment_results = {
                name: future.result() for name, future in futures.items()
            }
        audit_totals = enrichment_results.get("audit", {})
        ksb_counts = enrichment_results.get("ksb", {})
        canonical_metrics = enrichment_results.get("canonical", {})
        review_history = enrichment_results.get("reviews", {})
        latest_activities = enrichment_results.get("latest", {})
        aptem_by_profile = caseload_aptem_ids(rows)
        for row, learner in zip(rows, learners):
            apply_audit_hour_totals(learner, audit_totals.get(int(row.id)))
            apply_evidenced_ksb_count(learner, ksb_counts.get(int(row.id)))
            learner_metrics = canonical_metrics.get(int(row.id))
            if paginated and learner_metrics is not None and "_ksb_evidence_sources" in learner_metrics:
                evidenced_codes = {
                    clean_text(code).upper()
                    for source in learner_metrics.get("_ksb_evidence_sources") or []
                    for code in source.get("codes") or []
                    if clean_text(code)
                }
                apply_evidenced_ksb_count(learner, len(evidenced_codes))
            apply_canonical_learner_metrics(learner, learner_metrics, learner_workspace=paginated)
            apply_canonical_ksb_evidence(learner, learner_metrics, getattr(getattr(row, "_caseload_source", None), "aptem_id", None))
            apply_aptem_variance_status(learner, aptem_by_profile.get(int(row.id)))
            imported = review_history.get(int(row.id), {})
            last_mcm = _latest_completed_review_date(imported.get("mcm", []))
            last_pr = _latest_completed_review_date([
                review for review in imported.get("reviews", [])
                if imported_review_category(review.get("type")) == "progress-review"
            ])
            if last_mcm:
                learner["lastReview"] = last_mcm
            if imported:
                learner["lastProgressReview"] = last_pr or "--"
            if paginated:
                apply_latest_learning_activity(learner, latest_activities.get(int(row.id)))
        if paginated:
            review_dates = dashboard_latest_completed_review_dates(
                rows, owner_email=owner_email, owner_name="Coach",
            )
            attendance_rows = dashboard_attendance_rows(
                rows, learners, aptem_by_profile=aptem_by_profile,
            )
            attendance_by_id = {
                to_int(entry.get("id")): entry for entry in attendance_rows
                if to_int(entry.get("id")) is not None
            }
            for row, learner in zip(rows, learners):
                dates = review_dates.get(int(row.id), {})
                learner.update(dates)
                if "lastPr" in dates:
                    learner["lastProgressReview"] = dates["lastPr"] or "--"
                if dates.get("lastMcm"):
                    learner["lastReview"] = dates["lastMcm"]
                apply_attendance_summary(learner, attendance_by_id.get(int(row.id)))
        for learner in learners:
            apply_otjh_to_date_metrics(learner)
    except Exception:
        logger.exception("coach_caseload_load_failed coach_account_id=%s", owner_email)
        if paginated and not refresh_live_snapshots and owns_caseload_lock:
            release_caseload_lock(caseload_lock_key)
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load coach caseload data.",
            status=503,
        )

    owner_name = coach_staff_display_name(owner_email) or next(
        (clean_text(learner.get("coachName")) for learner in learners if clean_text(learner.get("coachName"))),
        "Coach",
    )
    response_payload = {
            "owner": {"name": owner_name, "email": owner_email},
            "learners": learners,
        }
    if paginated:
        response_payload = {"owner": response_payload["owner"], "results": learners, "pagination": pagination, "filterOptions": filter_options}
    if not refresh_live_snapshots:
        cache_caseload(caseload_cache_key, response_payload, 300 if paginated else 30)
    if paginated and not refresh_live_snapshots and owns_caseload_lock:
        release_caseload_lock(caseload_lock_key)
    _coach_perf("caseload", "total", endpoint_started, learner_count=len(learners))
    return JsonResponse(response_payload)


@coach_access_required
def coach_caseload_coach_rag(request, learner_id):
    if request.method not in ("GET", "PATCH", "PUT"):
        return JsonResponse({"detail": "Method not allowed."}, status=405)

    owner_email = authenticated_coach_email(request)
    learner_queryset = LearnerProfile.objects.annotate(
        coach_email_key=Lower(Trim("coach_email")),
    ).filter(
        id=learner_id,
        coach_email_key=normalize_email(owner_email),
    )

    if request.method == "GET":
        enrolment_id = learner_queryset.values_list("enrolment_id", flat=True).first()
        if enrolment_id is None:
            return JsonResponse({"detail": "Learner not found."}, status=404)
        return JsonResponse({"id": str(learner_id), "coachRag": None, "available": False})

    try:
        payload = parse_json_body(request)
        validator = ObjectValidator(payload)
        raw_rag = validator.text("coachRag", lower=True)
        if raw_rag and raw_rag not in COACH_RAG_LABELS:
            validator.error("coachRag", "Must be one of: green, amber, red.")
        validator.check()
        coach_rag = raw_rag or None
    except ValidationError as exc:
        return validation_error_response(exc)

    if not learner_queryset.exists():
        return JsonResponse({"detail": "Learner not found."}, status=404)
    return coach_error(
        request,
        code="coach_rag_unavailable",
        message="Coach RAG is temporarily unavailable in the normalized schema.",
        status=503,
    )


@coach_access_required
@require_GET
def coach_evidence_awaiting_review(request):
    owner_email = authenticated_coach_email(request)

    try:
        items, caseload_learners = fetch_evidence_file_queue(owner_email)
    except Exception:
        logger.exception("coach_evidence_queue_load_failed coach_account_id=%s", owner_email)
        return coach_error(
            request,
            code="database_unavailable",
            message="Unable to load coach evidence awaiting review data.",
            status=503,
        )

    return JsonResponse(
        {
            "owner": {"email": owner_email},
            "summary": {
                "caseloadLearners": len(caseload_learners),
                "queueLearners": len(items),
                "pendingItems": sum(item["pendingEvidence"] for item in items),
                "totalEvidence": sum(item["totalEvidence"] for item in items),
            },
            "items": items,
        }
    )
