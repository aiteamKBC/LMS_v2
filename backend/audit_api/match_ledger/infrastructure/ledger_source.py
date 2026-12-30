"""Read Audit.learner_match rows for the served programme, with a short per-source cache.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import json
import time

from audit_api.db_source import cache_scope, resolve
from audit_api.learner_exclusions import is_excluded_learner
from audit_api.match_ledger.domain.structure_mapping import (
    _activities_for_row,
    _month_hours_for_row,
    _otjh_for_row,
)
from django.db import connections
from learner_api.aptem_identity import APTEM_IDENTITY_CTES


# The one programme these endpoints serve. Kept as an exact match (not a
# substring/ILIKE) so cohort variants like "... PCP - May 25" are excluded.
PROGRAMME_NAME = "Level 6 Project Controls Professional"
# Audit.learner_match is stored on the enrolment database branch.
CONN = "enrolment"
# Each programme_structure blob is multi-megabyte (thousands of activities), and
# the UI fires several calls per page. Cache the flattened result briefly so the
# repeated fetch+parse+flatten cost is paid once, not on every request.
_CACHE_TTL_SECONDS = 20
# Keyed by database source: the live workspace and the HOURS-TEST clone read
# different rows, so they must never serve each other's cached copy.
_cache = {}


def _load_rows():
    now = time.monotonic()
    entry = _cache.get(cache_scope())
    if entry and entry["rows"] is not None and now < entry["expires_at"]:
        return entry["rows"]
    rows = _fetch_rows()
    _cache[cache_scope()] = {"rows": rows, "expires_at": now + _CACHE_TTL_SECONDS}
    return rows


def _fetch_rows():
    """Fetch the 6 exact-programme learners from Audit.learner_match and return
    one dict per learner: aptem_id, name, flattened activities, and the curated
    per-period hour totals."""
    with connections[resolve(CONN)].cursor() as cur:
        # The column is `json` (not jsonb). Using `->>` directly (no ::jsonb
        # cast) avoids converting every row's multi-MB blob to jsonb just to
        # read the programme name — roughly halves the query time.
        cur.execute(
            f'''with {APTEM_IDENTITY_CTES}
            select lm.aptem_id, lm.learner_name, lm.learner_email,
                   lm.programme_structure, lm.aptem_training_plan,
                   lm.programme_name, profile.program_status,
                   profile.break_in_learning, owner.coach_name,
                   owner.coach_email
            from "Audit".learner_match lm
            left join lateral (
                select program_status, "Break in learning" as break_in_learning
                from fetching_evidence.aptem_cv_contracts_probe
                where learner_id = lm.aptem_id
                order by fetched_at desc nulls last, id desc
                limit 1
            ) profile on true
            left join lateral (
                select coach_name, coach_email
                from aptem_identity
                where aptem_id = lm.aptem_id
                limit 1
            ) owner on true
            where lm.programme_structure ->> 'programme' = %s
            order by lm.learner_name, lm.aptem_id
            ''',
            [PROGRAMME_NAME],
        )
        rows = cur.fetchall()

    learners = []
    for (
        aptem_id, learner_name, learner_email, structure, training_plan,
        programme_name, program_status, break_in_learning, coach_name,
        coach_email,
    ) in rows:
        if is_excluded_learner(aptem_id, learner_name):
            continue
        # psycopg may hand json/jsonb back as a decoded dict or as raw text
        # depending on the configured loaders — normalise to a dict either way.
        if isinstance(structure, str):
            try:
                structure = json.loads(structure)
            except ValueError:
                structure = None
        if isinstance(training_plan, str):
            try:
                training_plan = json.loads(training_plan)
            except ValueError:
                training_plan = None
        if isinstance(break_in_learning, str):
            try:
                break_in_learning = json.loads(break_in_learning)
            except ValueError:
                break_in_learning = None
        break_in_learning = break_in_learning if isinstance(break_in_learning, dict) else {}
        name = learner_name or f"Learner {aptem_id}"
        otjh_summary, otjh_months = _otjh_for_row(structure)
        learners.append({
            "aptem_id": aptem_id,
            "name": name,
            "otjh_summary": otjh_summary,
            "otjh_months": otjh_months,
            "email": learner_email,
            "programme_name": programme_name or PROGRAMME_NAME,
            "program_status": program_status or "Unknown",
            "has_break_in_learning": (
                bool(break_in_learning.get("has_break_in_learning"))
                or str(program_status or "").strip().lower() == "onbreak"
            ),
            "coach": {
                "name": coach_name or None,
                "email": coach_email or None,
            },
            "training_plan": training_plan if isinstance(training_plan, list) else [],
            "activities": _activities_for_row(aptem_id, name, structure),
            "month_hours": _month_hours_for_row(structure),
        })
    return learners


def _fetch_profile_row(learner_key):
    """Fetch one profile row across all programmes.

    The cached ledger rows are intentionally scoped to the original PCP summary
    cohort. Profile links now come from the live all-programme cohort feed, so a
    learner outside that subset still needs the same rich profile payload.
    """
    with connections[resolve(CONN)].cursor() as cur:
        cur.execute(
            f'''with {APTEM_IDENTITY_CTES}
            select lm.aptem_id, lm.learner_name, lm.learner_email,
                   lm.programme_structure, lm.aptem_training_plan,
                   lm.programme_name, profile.program_status,
                   profile.break_in_learning, owner.coach_name,
                   owner.coach_email
            from "Audit".learner_match lm
            left join lateral (
                select program_status, "Break in learning" as break_in_learning
                from fetching_evidence.aptem_cv_contracts_probe
                where learner_id = lm.aptem_id
                order by fetched_at desc nulls last, id desc
                limit 1
            ) profile on true
            left join lateral (
                select coach_name, coach_email
                from aptem_identity
                where aptem_id = lm.aptem_id
                limit 1
            ) owner on true
            where lm.aptem_id::text = %s
               or lower(btrim(lm.learner_name)) = %s
            order by lm.learner_name, lm.aptem_id
            limit 1
            ''',
            [learner_key, learner_key],
        )
        row = cur.fetchone()
    if row is None:
        return _fetch_profile_source_row(learner_key)

    (
        aptem_id, learner_name, learner_email, structure, training_plan,
        programme_name, program_status, break_in_learning, coach_name,
        coach_email,
    ) = row
    if is_excluded_learner(aptem_id, learner_name):
        return None
    if isinstance(structure, str):
        try:
            structure = json.loads(structure)
        except ValueError:
            structure = None
    if isinstance(training_plan, str):
        try:
            training_plan = json.loads(training_plan)
        except ValueError:
            training_plan = None
    if isinstance(break_in_learning, str):
        try:
            break_in_learning = json.loads(break_in_learning)
        except ValueError:
            break_in_learning = None
    break_in_learning = break_in_learning if isinstance(break_in_learning, dict) else {}
    name = learner_name or f"Learner {aptem_id}"
    otjh_summary, otjh_months = _otjh_for_row(structure)
    return {
        "aptem_id": aptem_id,
        "name": name,
        "otjh_summary": otjh_summary,
        "otjh_months": otjh_months,
        "email": learner_email,
        "programme_name": programme_name or PROGRAMME_NAME,
        "program_status": program_status or "Unknown",
        "has_break_in_learning": (
            bool(break_in_learning.get("has_break_in_learning"))
            or str(program_status or "").strip().lower() == "onbreak"
        ),
        "coach": {
            "name": coach_name or None,
            "email": coach_email or None,
        },
        "training_plan": training_plan if isinstance(training_plan, list) else [],
        "activities": _activities_for_row(aptem_id, name, structure),
        "month_hours": _month_hours_for_row(structure),
    }


def _fetch_profile_source_row(learner_key):
    """Build a profile shell from fetching_evidence when learner_match lags.

    Newly added learners can appear in the live cohort/contracts data before the
    nightly learner_match enrichment has produced programme_structure. Returning
    a same-shaped learner dict lets the profile page auto-exist immediately; the
    rich sections that are already keyed by aptem_id are still loaded below by
    _load_profile_sources.
    """
    with connections[resolve(CONN)].cursor() as cur:
        cur.execute(
            f'''with {APTEM_IDENTITY_CTES}
            select contracts.learner_id, contracts.full_name, contracts.email,
                   contracts.program_name, contracts.program_status,
                   contracts."Break in learning", owner.coach_name,
                   owner.coach_email
            from fetching_evidence.aptem_cv_contracts_probe contracts
            left join lateral (
                select coach_name, coach_email
                from aptem_identity
                where aptem_id = contracts.learner_id
                limit 1
            ) owner on true
            where contracts.learner_id::text = %s
               or lower(btrim(contracts.full_name)) = %s
               or lower(btrim(contracts.email)) = %s
            order by contracts.fetched_at desc nulls last, contracts.id desc
            limit 1
            ''',
            [learner_key, learner_key, learner_key],
        )
        row = cur.fetchone()
    if row is None or row[0] is None:
        return None

    aptem_id, learner_name, learner_email, programme_name, program_status, break_in_learning, coach_name, coach_email = row
    if is_excluded_learner(aptem_id, learner_name):
        return None
    if isinstance(break_in_learning, str):
        try:
            break_in_learning = json.loads(break_in_learning)
        except ValueError:
            break_in_learning = None
    break_in_learning = break_in_learning if isinstance(break_in_learning, dict) else {}
    name = learner_name or f"Learner {aptem_id}"
    return {
        "aptem_id": aptem_id,
        "name": name,
        "otjh_summary": {},
        "otjh_months": {},
        "email": learner_email,
        "programme_name": programme_name or "Unknown programme",
        "program_status": program_status or "Unknown",
        "has_break_in_learning": (
            bool(break_in_learning.get("has_break_in_learning"))
            or str(program_status or "").strip().lower() == "onbreak"
        ),
        "coach": {
            "name": coach_name or None,
            "email": coach_email or None,
        },
        "training_plan": [],
        "activities": [],
        "month_hours": {},
    }


def _learner_id(name):
    """Stable slug used as the learner filter key. Mirrors the original MRE
    app convention (id == lowercased name) so the existing UI links/dropdowns
    keep working without change."""
    return (name or "").strip().lower()
