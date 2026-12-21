"""Load the profile learner and every source the learner profile shows.

Moved from manual_audit_api/match_ledger_views.py unchanged.
"""
import json
import re
from audit_api.learner_exclusions import is_excluded_learner
from urllib.parse import quote

from django.db import connections
from learner_api.aptem_identity import APTEM_IDENTITY_CTES
from manual_audit_api.common import CONN
from manual_audit_api.contract_documents import (
    ensure_contract_archive_table,
    ensure_contract_uploads_table,
)
from manual_audit_api.evidence_documents import ensure_evidence_override_table
from manual_audit_api.match_ledger.domain.contract_dates import _NO_SIGNATURE_DATES
from manual_audit_api.match_ledger.domain.profile_values import (
    _contract_sort_key,
    _first_employment_details,
    _normalise_levy_status,
    _partition_evidence_items,
    _skill_radar_codes,
    _skill_radar_entry_sort_key,
    _skill_radar_score_values,
    _skill_radar_snapshot_entries,
    _skill_radar_text_category,
)
from manual_audit_api.match_ledger.infrastructure.contract_signatures import (
    _contract_signature_dates_many,
)


def _load_profile_learner(learner_key):
    """Resolve one learner from the Manual_audit mirror.

    ``Manual_audit.learners`` is this workspace's canonical learner list (a
    synced copy of ``Last_audit.learners``). The Training Plan is joined from
    the shared ``Audit.learner_match.aptem_training_plan`` by Aptem ID.
    """
    with connections[CONN].cursor() as cursor:
        cursor.execute(
            '''
            select l.aptem_id, l.learner_name, l.learner_email,
                   l.programme_name, l.programme_status,
                   l.coach_name, l.coach_email,
                   lm.aptem_training_plan
            from "Manual_audit".learners l
            left join "Audit".learner_match lm
              on lm.aptem_id = l.aptem_id
            where l.aptem_id::text = %s
               or lower(l.learner_name) = %s
            order by case when l.aptem_id::text = %s then 0 else 1 end
            limit 1
            ''',
            [learner_key, learner_key, learner_key],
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

    Reference reads (contracts probe, skills radar, certifications, ILR,
    evidence) come from the shared source tables; every auditor write is read
    back from the ``Manual_audit`` tables this app owns.
    """
    contracts = []
    skill_entries = []
    certifications = []
    employment = None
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

    with connections[CONN].cursor() as cursor:
        ensure_contract_archive_table(cursor)
        ensure_contract_uploads_table(cursor)
        cursor.execute(
            '''
            select contracts.id, coalesce(nullif(archive.display_name, ''), contracts.document_name), contracts.status, contracts.date,
                   contracts.learner_signed_date, contracts.fully_signed_date,
                   contracts.requested_date, contracts.program_name,
                   contracts.program_start_date, contracts.planned_end_date,
                   contracts.file, contracts.azure_path,
                   archive.archived_at, archive.archived_by
            from fetching_evidence.aptem_cv_contracts_probe contracts
            left join "Manual_audit".contract_document_archive archive
              on archive.contract_id = contracts.id
            where contracts.learner_id = %s
              and archive.deleted_at is null
            order by contracts.date desc nulls last, contracts.id desc
            ''',
            [aptem_id],
        )
        probe_rows = cursor.fetchall()

        # Manual uploads live in this workspace's own table, so they never leak
        # into the automatic audit workspace.
        cursor.execute(
            '''
            select id, coalesce(nullif(display_name, ''), document_name), status, date,
                   programme, azure_path, archived_at, archived_by
            from "Manual_audit".contract_uploads
            where learner_id = %s and deleted_at is null
            order by date desc nulls last, id desc
            ''',
            [aptem_id],
        )
        upload_rows = cursor.fetchall()

        # Resolve every contract's document-extracted signature dates in one
        # batched, cached, parallel pass (per-row sequential Azure downloads
        # made the profile take ~15s on a cold load).
        signature_map = _contract_signature_dates_many(
            cursor,
            [(row[11], row[1]) for row in probe_rows] + [(row[5], row[1]) for row in upload_rows],
        )

        for row in probe_rows:
            signature_dates = signature_map.get(str(row[11] or ""), _NO_SIGNATURE_DATES)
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
                "file": f"/manual_audit_api/contracts/{row[0]}/open" if row[11] else row[10],
                "download_file": row[10],
                "azure_path_available": bool(row[11]),
                "archived": bool(row[12]),
                "archived_at": row[12],
                "archived_by": row[13],
            })

        for row in upload_rows:
            signature_dates = signature_map.get(str(row[5] or ""), _NO_SIGNATURE_DATES)
            contracts.append({
                "id": f"manual-{row[0]}",
                "document_name": row[1] or "Contract",
                "status": row[2] or "Uploaded",
                "date": row[3],
                "learner_signed_date": signature_dates.get("learner_signed_date"),
                "fully_signed_date": signature_dates.get("fully_signed_date"),
                "document_learner_signed_date": signature_dates.get("learner_signed_date"),
                "document_fully_signed_date": signature_dates.get("fully_signed_date"),
                "metadata_learner_signed_date": None,
                "metadata_fully_signed_date": None,
                "learner_signed_date_source": "document" if signature_dates.get("learner_signed_date") else "metadata",
                "fully_signed_date_source": "document" if signature_dates.get("fully_signed_date") else "metadata",
                "requested_date": None,
                "programme": row[4],
                "programme_start_date": None,
                "planned_end_date": None,
                "file": f"/manual_audit_api/contracts/manual-{row[0]}/open" if row[5] else None,
                "download_file": None,
                "azure_path_available": bool(row[5]),
                "archived": bool(row[6]),
                "archived_at": row[6],
                "archived_by": row[7],
            })
        contracts.sort(key=_contract_sort_key, reverse=True)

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
            select characteristic_name, assessed_level,
                   raw -> 'score' ->> 'achieved',
                   raw -> 'score' ->> 'maximum'
            from fetching_evidence.aptem_skills_radar_probe
            where learner_id = %s
              and coalesce(raw -> 'score' ->> 'achieved', assessed_level::text) is not null
            order by characteristic_name
            ''',
            [aptem_id],
        )
        for characteristic, assessed_level, achieved_value, maximum_value in cursor.fetchall():
            name = (characteristic or "").strip()
            score, maximum = _skill_radar_score_values(
                assessed_level,
                achieved_value,
                maximum_value,
            )
            # Two source formats coexist in aptem_skills_radar_probe:
            #  - Project Controls: "Understanding of X (Knowledge) - K7: ..."
            #  - Marketing:        "K3: I understand ..." / "S1: I can ..." / "B6: Acting ..."
            # Classifying by the (Knowledge|Skill|Behaviour) suffix alone dumped
            # every Marketing row into Skills, leaving the profile's Knowledge
            # and Behaviours groups empty for those programmes.
            legacy = re.match(r"Understanding of (.+?) \((Knowledge|Skill|Behaviour)\)", name)
            coded = re.match(r"([KSB])\d+\s*[:.\-]", name, flags=re.IGNORECASE)
            if legacy:
                domain = legacy.group(1).strip()
                score_type = legacy.group(2).lower()
            elif coded:
                description = re.sub(r"^\s*[KSB]\d+\s*[:.\-]\s*", "", name, flags=re.IGNORECASE).strip()
                domain = _skill_radar_text_category(description)
                score_type = {"K": "knowledge", "S": "skill", "B": "behaviour"}[coded.group(1).upper()]
            else:
                domain = name.split(" - ")[0].strip() or "Skill"
                score_type = "skill"
            field = {"knowledge": "knowledge", "skill": "skill_score", "behaviour": "behaviour"}[score_type]
            skill_entries.append({
                "skill": name or domain,
                "domain": domain,
                "ksb_codes": _skill_radar_codes(name),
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
            if isinstance(employment_value, str):
                try:
                    employment_value = json.loads(employment_value)
                except ValueError:
                    employment_value = []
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
            if employment is None:
                employment = _first_employment_details(employment_value)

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
                       learn_start_date, learn_plan_end_date, completion_status,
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
                    "learner_address": delivery[6],
                    "learner_postcode": delivery[7],
                    "employer_postcode": delivery[8],
                    "first_evidence_date": None,
                    "first_evidence_items": [],
                    "archived_evidence_items": [],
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
                           false as uploaded
                    from candidates
                    left join "Manual_audit".learner_evidence_overrides overrides
                      on overrides.learner_id = %s
                     and overrides.is_uploaded = false
                     and overrides.source_evidence_id::text = candidates.evidence_id
                    union all
                    select uploads.evidence_id, uploads.document_name,
                           uploads.component_name, uploads.evidence_kind,
                           uploads.evidence_status, null, null, uploads.evidence_date,
                           uploads.archived_at is not null as archived,
                           uploads.deleted_at is not null as deleted,
                           true as uploaded
                    from "Manual_audit".learner_evidence_overrides uploads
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
                            "file": f"/manual_audit_api/evidence/{quote(str(row[0]), safe='')}/open?learner_id={aptem_id}" if row[0] else None,
                            "content": row[6],
                            "date": row[7],
                            "archived": bool(row[8]),
                            "deleted": bool(row[9]),
                            "uploaded": bool(row[10]),
                        }
                        for row in evidence_rows
                    ]
                    first_date, first_items, archived_items = _partition_evidence_items(evidence_items)
                    learning_delivery["archived_evidence_items"] = archived_items
                    learning_delivery["first_evidence_date"] = first_date
                    learning_delivery["first_evidence_items"] = first_items

    # Do not merge same-domain/same-dimension rows: K1 and K30 can both belong
    # to Strategic Project Management and must remain distinct assessments.
    skills_radar = sorted(skill_entries, key=_skill_radar_entry_sort_key)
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
