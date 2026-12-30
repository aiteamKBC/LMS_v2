"""Load the profile learner and every source the learner profile shows.

Moved from audit_api/learner_match_ledger_views.py unchanged.
"""
import json
import re
from urllib.parse import quote

from audit_api.contract_documents import ensure_contract_archive_table
from audit_api.db_source import resolve
from audit_api.evidence_documents import ensure_evidence_override_table
from audit_api.learner_exclusions import is_excluded_learner
from audit_api.match_ledger.domain.profile_values import (
    _break_evidence_items,
    _cv_employment_terms,
    _employer_details_from_contract_profile,
    _last_learning_evidence_items,
    _merge_matching_cv_employment_terms,
    _normalise_levy_status,
    _partition_evidence_items,
    _skill_radar_characteristic,
    _skill_radar_codes,
    _skill_radar_entry_sort_key,
    _skill_radar_score_values,
    _skill_radar_snapshot_entries,
)
from audit_api.match_ledger.infrastructure.contract_files import _contract_signature_dates
from audit_api.match_ledger.infrastructure.ledger_source import CONN
from audit_api.profile_overrides import (
    apply_break_overrides,
    apply_profile_overrides,
    get_profile_overrides,
)
from django.db import connections
from learner_api.aptem_identity import APTEM_IDENTITY_CTES


def _load_profile_learner(learner_key):
    """Resolve one Aptem-first learner without loading the legacy PCP cohort.

    ``Last_audit.learners`` is the canonical learner list. The Training Plan
    follows the deployed profile and is joined from
    ``Audit.learner_match.aptem_training_plan`` by Aptem ID.
    """
    with connections[resolve(CONN)].cursor() as cursor:
        cursor.execute(
            f'''with {APTEM_IDENTITY_CTES}
            select l.aptem_id,
                   coalesce(nullif(identity.full_name, ''), l.learner_name),
                   coalesce(nullif(identity.email, ''), l.learner_email),
                   coalesce(nullif(identity.programme_name, ''), l.programme_name),
                   coalesce(nullif(identity.programme_status, ''), l.programme_status) as programme_status,
                   coalesce(nullif(identity.coach_name, ''), l.coach_name) as coach_name,
                   coalesce(nullif(identity.coach_email, ''), l.coach_email) as coach_email,
                   lm.aptem_training_plan
            from "Last_audit".learners l
            left join "Audit".learner_match lm
              on lm.aptem_id = l.aptem_id
            left join aptem_identity identity on identity.aptem_id = l.aptem_id
            where l.aptem_id::text = %s
               or lower(l.learner_name) = %s
            order by case when l.aptem_id::text = %s then 0 else 1 end
            limit 1
            ''',
            [learner_key, learner_key, learner_key],
        )
        row = cursor.fetchone()

    if row is None:
        # Some valid Aptem learners (for example a withdrawn learner imported
        # only through the ILR feed) have not yet reached
        # ``Last_audit.learners``.  Keep the Aptem ID as the canonical identity
        # and expose the learner only when an ILR delivery proves that the
        # record belongs to the audit cohort.
        with connections[CONN].cursor() as cursor:
            cursor.execute(
                f'''with {APTEM_IDENTITY_CTES}
                select identity.aptem_id, identity.full_name, identity.email,
                       identity.programme_name, identity.programme_status,
                       identity.coach_name, identity.coach_email,
                       lm.aptem_training_plan
                from aptem_identity identity
                left join "Audit".learner_match lm
                  on lm.aptem_id = identity.aptem_id
                where (
                        identity.aptem_id::text = %s
                        or lower(btrim(identity.full_name)) = %s
                        or lower(btrim(identity.email)) = %s
                        or exists (
                            select 1 from "Learner".aptem_historical_emails historical_email
                            where historical_email.aptem_id=identity.aptem_id
                              and lower(btrim(historical_email.email))=%s
                        )
                      )
                order by case when identity.aptem_id::text = %s then 0 else 1 end
                limit 1
                ''',
                [learner_key, learner_key, learner_key, learner_key, learner_key],
            )
            row = cursor.fetchone()

    if row is None:
        return None

    (
        aptem_id, learner_name, learner_email, programme_name,
        programme_status, coach_name, coach_email, training_plan,
    ) = row
    if is_excluded_learner(aptem_id, learner_name):
        return None
    return {
        "aptem_id": aptem_id,
        "name": learner_name,
        "email": learner_email,
        "programme_name": programme_name,
        "programme_status": programme_status,
        "coach": {"name": coach_name, "email": coach_email},
        "training_plan": training_plan,
    }


def _load_profile_sources(aptem_id, learner_email, learner_name=None):
    """Read the profile's external sources without retaining user selection.

    Every query is keyed by this request's learner id/email. The returned data
    is request-local and safe when different learners are viewed concurrently.
    """
    profile_overrides = get_profile_overrides(aptem_id)
    contracts = []
    skill_entries = []
    certifications = []
    employment = None
    cv_employment_candidates = []
    learning_delivery = {}
    programme_understanding = {
        "understanding_programme": None,
        "career_development_progression": None,
    }
    programme_status = "Unknown"
    break_in_learning = {
        "has_break_in_learning": False,
        "last_learning_date": None,
        "expected_return_date": None,
        "has_return_to_learning": False,
        "return_to_learning_date": None,
        "revised_learning_planned_end_date": None,
    }

    with connections[resolve(CONN)].cursor() as cursor:
        ensure_contract_archive_table(cursor)
        cursor.execute(
            '''
            select contracts.id, coalesce(nullif(archive.display_name, ''), contracts.document_name), contracts.status, contracts.date,
                   contracts.learner_signed_date, contracts.fully_signed_date,
                   contracts.requested_date, contracts.program_name,
                   contracts.program_start_date, contracts.planned_end_date,
                   contracts.file, contracts.azure_path,
                   archive.archived_at, archive.archived_by
            from fetching_evidence.aptem_cv_contracts_probe contracts
            left join "Audit".contract_document_archive archive
              on archive.contract_id = contracts.id
            where contracts.learner_id = %s
              and archive.deleted_at is null
            order by contracts.date desc nulls last, contracts.id desc
            ''',
            [aptem_id],
        )
        for row in cursor.fetchall():
            signature_dates = _contract_signature_dates(row[11], row[1])
            document_learner_signed_date = signature_dates.get("learner_signed_date")
            document_fully_signed_date = signature_dates.get("fully_signed_date")
            learner_signed_date = document_learner_signed_date or row[4]
            fully_signed_date = document_fully_signed_date or row[5]
            contracts.append({
                "id": str(row[0]),
                "document_name": row[1] or "Contract",
                "status": row[2] or "Unknown",
                "date": row[3],
                "learner_signed_date": learner_signed_date,
                "fully_signed_date": fully_signed_date,
                "document_learner_signed_date": document_learner_signed_date,
                "document_fully_signed_date": document_fully_signed_date,
                "metadata_learner_signed_date": row[4],
                "metadata_fully_signed_date": row[5],
                "learner_signed_date_source": "document" if document_learner_signed_date else "metadata",
                "fully_signed_date_source": "document" if document_fully_signed_date else "metadata",
                "requested_date": row[6],
                "programme": row[7],
                "programme_start_date": row[8],
                "planned_end_date": row[9],
                "file": f"/audit_api/contracts/{row[0]}/open" if row[11] else row[10],
                "download_file": row[10],
                "azure_path_available": bool(row[11]),
                "archived": bool(row[12]),
                "archived_at": row[12],
                "archived_by": row[13],
            })

        cursor.execute(
            '''
            select program_status, "Break in learning"
            from fetching_evidence.aptem_cv_contracts_probe
            where learner_id = %s and source <> 'audit_upload'
            order by fetched_at desc nulls last, id desc
            limit 1
            ''',
            [aptem_id],
        )
        status_row = cursor.fetchone()
        if status_row:
            programme_status = status_row[0] or "Unknown"
            break_value = status_row[1]
            if isinstance(break_value, str):
                try:
                    break_value = json.loads(break_value)
                except ValueError:
                    break_value = None
            if isinstance(break_value, dict):
                break_in_learning = {
                    "has_break_in_learning": bool(break_value.get("has_break_in_learning")),
                    "last_learning_date": break_value.get("last_learning_date"),
                    "expected_return_date": break_value.get("expected_return_date"),
                    "has_return_to_learning": bool(break_value.get("has_return_to_learning")),
                    "return_to_learning_date": break_value.get("return_to_learning_date"),
                    "revised_learning_planned_end_date": break_value.get("revised_learning_planned_end_date"),
                }
            if str(programme_status).strip().lower() == "onbreak":
                break_in_learning["has_break_in_learning"] = True
        break_in_learning = apply_break_overrides(break_in_learning, profile_overrides)

        cursor.execute(
            '''
            select
                coalesce(
                    "Programme understanding" ->> 'understanding_programme',
                    "Programme understanding" -> 'raw' ->> 'ExtendedILRModel_UnderstandingProgramme'
                ),
                coalesce(
                    "Programme understanding" ->> 'career_development_progression',
                    "Programme understanding" -> 'raw' ->> 'ExtendedILRModel_CareerDevelopmentProgression'
                )
            from fetching_evidence.aptem_cv_contracts_probe
            where learner_id = %s
              and "Programme understanding" is not null
            order by fetched_at desc nulls last, id desc
            limit 1
            ''',
            [aptem_id],
        )
        understanding_row = cursor.fetchone()
        if understanding_row:
            programme_understanding = {
                "understanding_programme": understanding_row[0] or None,
                "career_development_progression": understanding_row[1] or None,
            }

        cursor.execute(
            '''
            select distinct on (lower(btrim(characteristic_name)))
                   characteristic_name, assessed_level,
                   raw -> 'score' ->> 'achieved',
                   raw -> 'score' ->> 'maximum'
            from fetching_evidence.aptem_skills_radar_probe
            where learner_id = %s
              and coalesce(raw -> 'score' ->> 'achieved', assessed_level::text) is not null
            order by lower(btrim(characteristic_name)), fetched_at desc, id desc
            ''',
            [aptem_id],
        )
        for characteristic, assessed_level, achieved_value, maximum_value in cursor.fetchall():
            # Aptem can return programme Duties in the same payload as the
            # actual K/S/B characteristics. Duties have no KSB code and were
            # previously inflating Skills (for example 11 skills became 33)
            # and filling the radar with paragraph-length axis labels.
            if re.match(r"^\s*duty\s+\d+\b", str(characteristic or ""), re.IGNORECASE):
                continue
            domain, field = _skill_radar_characteristic(characteristic)
            score, maximum = _skill_radar_score_values(
                assessed_level,
                achieved_value,
                maximum_value,
            )
            characteristic_text = str(characteristic or "").strip()
            skill_entries.append({
                "skill": characteristic_text or domain,
                "domain": domain,
                "ksb_codes": _skill_radar_codes(characteristic_text),
                "knowledge": score if field == "knowledge" else None,
                "skill_score": score if field == "skill_score" else None,
                "behaviour": score if field == "behaviour" else None,
                "maximum": maximum,
            })

        if not skill_entries and str(programme_status).strip().lower() == "withdrawn":
            cursor.execute(
                '''
                select category, code, title, level
                from fetching_evidence.learner_ksbs
                where learner_id = %s and level is not null
                order by category, code
                ''',
                [aptem_id],
            )
            skill_entries.extend(_skill_radar_snapshot_entries(cursor.fetchall()))

        cursor.execute(
            '''
            select certifications, employment_details
            from fetching_evidence.aptem_cv_certifications
            where learner_id = %s
            order by updated_at desc nulls last, id desc
            ''',
            [aptem_id],
        )
        seen_certifications = set()
        for certification_value, employment_value in cursor.fetchall():
            if isinstance(certification_value, str):
                try:
                    certification_value = json.loads(certification_value)
                except ValueError:
                    certification_value = []
            if isinstance(certification_value, list):
                for certification in certification_value:
                    if not isinstance(certification, dict):
                        continue
                    key = (
                        str(certification.get("name") or "").strip().lower(),
                        str(certification.get("issuer") or "").strip().lower(),
                    )
                    if key in seen_certifications or not key[0]:
                        continue
                    seen_certifications.add(key)
                    certifications.append(certification)
            cv_employment_terms = _cv_employment_terms(employment_value)
            if cv_employment_terms:
                cv_employment_candidates.append(cv_employment_terms)

        cursor.execute(
            '''
            select learner_employer_details
            from fetching_evidence.aptem_cv_contracts_probe
            where learner_id = %s
              and learner_employer_details is not null
              and learner_employer_details <> '{}'::jsonb
            order by fetched_at desc nulls last, id desc
            limit 1
            ''',
            [aptem_id],
        )
        employer_row = cursor.fetchone()
        if employer_row:
            employment = _employer_details_from_contract_profile(employer_row[0])
        employment = _merge_matching_cv_employment_terms(employment, cv_employment_candidates)

        cursor.execute(
            f'''with {APTEM_IDENTITY_CTES}
            select levy_status
            from aptem_identity
            where aptem_id = %s
            limit 1
            ''',
            [aptem_id],
        )
        levy_row = cursor.fetchone()
        levy_status = _normalise_levy_status(levy_row[0] if levy_row else None)
        if levy_status:
            employment = dict(employment or {})
            employment["levy_status"] = levy_status

        if learner_email or learner_name:
            learner_email = str(learner_email or "").strip()
            learner_name = str(learner_name or "").strip()
            cursor.execute(
                '''
                select learn_ref_number, planned_hours, otj_actual_hours,
                       min(learn_start_date) over () as original_programme_start_date,
                       learn_plan_end_date, completion_status,
                       max(learn_actual_end_date) over () as actual_end_date,
                       nullif(
                           concat_ws(', ',
                               nullif(btrim(address_line_1), ''),
                               nullif(btrim(address_line_2), ''),
                               nullif(btrim(address_line_3), ''),
                               nullif(btrim(address_line_4), '')
                           ),
                           ''
                       ) as learner_address,
                       nullif(btrim(postcode), '') as learner_postcode,
                       nullif(btrim(delivery_location_postcode), '') as employer_postcode
                from "Audit".ilr_learning_deliveries
                where planned_hours is not null
                  and (
                    (%s <> '' and lower(btrim(email)) = lower(%s))
                    or
                    (%s <> '' and lower(btrim(concat_ws(' ', given_names, family_name))) = lower(%s))
                  )
                order by
                    case when %s <> '' and lower(btrim(email)) = lower(%s) then 0 else 1 end,
                    aim_seq_number, updated_at desc nulls last, id desc
                limit 1
                ''',
                [
                    learner_email, learner_email,
                    learner_name, learner_name,
                    learner_email, learner_email,
                ],
            )
            delivery = cursor.fetchone()
            if delivery:
                learning_delivery = {
                    "learner_reference": delivery[0],
                    "planned_hours": delivery[1],
                    "actual_hours": delivery[2],
                    "start_date": delivery[3],
                    "planned_end_date": delivery[4],
                    "completion_status": delivery[5],
                    "actual_end_date": delivery[6],
                    "last_learning_evidence_date": break_in_learning.get("last_learning_date") or delivery[6],
                    "learner_address": delivery[7],
                    "learner_postcode": delivery[8],
                    "employer_postcode": delivery[9],
                    "first_evidence_date": None,
                    "first_evidence_items": [],
                    "archived_evidence_items": [],
                    "last_learning_evidence_items": [],
                    "break_evidence_items": [],
                }
                ensure_evidence_override_table(cursor)
                cursor.execute(
                    '''
                    with raw_candidates as (
                        select
                            item ->> 'id' as evidence_id,
                            item ->> 'name' as evidence_name,
                            item ->> 'component_name' as component_name,
                            item ->> 'kind' as evidence_kind,
                            item ->> 'status' as evidence_status,
                            item ->> 'file' as evidence_file,
                            item ->> 'content' as evidence_content,
                            substring(item ->> 'created_date' from 1 for 10)::date as evidence_date
                        from fetching_evidence.learner_evidence learner_evidence
                        cross join lateral jsonb_array_elements(
                            case
                                when jsonb_typeof(learner_evidence.evidence) = 'array'
                                    then learner_evidence.evidence
                                else '[]'::jsonb
                            end
                        ) item
                        where learner_evidence.learner_id = %s
                          and ltrim(lower(coalesce(item ->> 'name', ''))) not like 'welcome%%'
                          and ltrim(lower(coalesce(item ->> 'component_name', ''))) not like 'welcome%%'
                          and coalesce(item ->> 'created_date', '') ~ '^\\d{4}-\\d{2}-\\d{2}'
                          and substring(item ->> 'created_date' from 1 for 10)::date >= %s
                    ), candidates as (
                        select distinct on (evidence_id)
                            evidence_id, evidence_name, component_name, evidence_kind,
                            evidence_status, evidence_file, evidence_content, evidence_date
                        from raw_candidates
                        order by evidence_id, evidence_date
                    )
                    select candidates.evidence_id, candidates.evidence_name,
                           candidates.component_name, candidates.evidence_kind,
                           candidates.evidence_status, candidates.evidence_file,
                           candidates.evidence_content,
                           coalesce(overrides.evidence_date, candidates.evidence_date) as evidence_date,
                           overrides.archived_at is not null as archived,
                           overrides.deleted_at is not null as deleted,
                           false as uploaded,
                           null::bigint as source_activity_id,
                           null::text as source_activity_month,
                           null::text as source_activity_category
                    from candidates
                    left join "Audit".learner_evidence_overrides overrides
                      on overrides.learner_id = %s
                     and overrides.is_uploaded = false
                     and overrides.source_evidence_id::text = candidates.evidence_id
                    union all
                    select uploads.evidence_id, uploads.document_name,
                           uploads.component_name, uploads.evidence_kind,
                           uploads.evidence_status, null, null, uploads.evidence_date,
                           uploads.archived_at is not null as archived,
                           uploads.deleted_at is not null as deleted,
                           true as uploaded,
                           uploads.source_activity_id,
                           uploads.source_activity_month,
                           uploads.source_activity_category
                    from "Audit".learner_evidence_overrides uploads
                    where uploads.learner_id = %s and uploads.is_uploaded = true
                    order by evidence_date, evidence_id
                    ''',
                    [aptem_id, delivery[3], aptem_id, aptem_id],
                )
                evidence_rows = cursor.fetchall()
                if evidence_rows:
                    evidence_items = [
                        {
                            "id": row[0],
                            "name": row[1] or "Untitled evidence",
                            "component_name": row[2] or "",
                            "kind": row[3] or "",
                            "status": row[4] or "",
                            "file": f"/audit_api/evidence/{quote(str(row[0]), safe='')}/open?learner_id={aptem_id}" if row[0] and row[11] is None else None,
                            "content": row[6],
                            "date": row[7],
                            "archived": bool(row[8]),
                            "deleted": bool(row[9]),
                            "uploaded": bool(row[10]),
                            "source_activity_id": row[11],
                            "source_activity_month": row[12],
                            "source_activity_category": row[13],
                        }
                        for row in evidence_rows
                    ]
                    first_date, first_items, archived_items = _partition_evidence_items(evidence_items)
                    learning_delivery["archived_evidence_items"] = archived_items
                    learning_delivery["first_evidence_date"] = first_date
                    learning_delivery["first_evidence_items"] = first_items
                    learning_delivery["last_learning_evidence_items"] = _last_learning_evidence_items(
                        evidence_items,
                        learning_delivery.get("last_learning_evidence_date"),
                    )
                    learning_delivery["break_evidence_items"] = _break_evidence_items(
                        evidence_items,
                        break_in_learning.get("return_to_learning_date"),
                    )

    # Keep every assessed characteristic as its own radar axis. A programme can
    # legitimately have two Knowledge rows in the same domain (for example
    # Strategic Project Management K1 and K30); grouping by domain + dimension
    # used to overwrite one of those rows.
    skills_radar = sorted(skill_entries, key=_skill_radar_entry_sort_key)
    employment, learning_delivery = apply_profile_overrides(
        employment,
        learning_delivery,
        profile_overrides,
    )
    return {
        "contracts": contracts,
        "skills_radar": skills_radar,
        "certifications": certifications,
        "employment": employment,
        "learning_delivery": learning_delivery,
        "programme_understanding": programme_understanding,
        "programme_status": programme_status,
        "break_in_learning": break_in_learning,
    }
