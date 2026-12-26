"""The Deep Dive record payload: workbook fields with the live LMS fields laid over them."""
from qms_api.deep_dive.domain.record_fields import _merged_operational, _raw_text, _text


def _serialize(record, context=None, reviewer_names=None):
    raw = dict(record.raw or {})
    authoritative = (context or {}).get(str(record.lms_learner_id))
    postcode = _text((authoritative or {}).get("postcode")) or _raw_text(
        raw, "postcode", "learnerPostcode", "learner_postcode",
    )
    reviewer_value = _text(record.reviewed_by, 255)
    reviewer_label = (reviewer_names or {}).get(reviewer_value.casefold(), reviewer_value)
    if authoritative:
        # Keep planning fields from the workbook, while overlaying the live
        # LMS fields that the dashboard must not invent or label as "Not matched".
        raw = {
            **raw,
            **{key: value for key, value in authoritative.items() if value},
        }
    operational = _merged_operational(authoritative, record.operational_overrides)
    source_bil = ((authoritative or {}).get("operational") or {}).get("compliance", {}).get("bilRecord")
    bil_override = "bilRecord" in ((record.operational_overrides or {}).get("compliance") or {})
    operational["compliance"] = {
        **(operational.get("compliance") or {}),
        "bilSource": source_bil,
        "bilOverridden": bil_override,
    }
    return {
        "id": str(record.id),
        "identityKey": record.identity_key,
        "sourceFileName": record.source_file_name,
        "sourceFileHash": record.source_file_hash,
        "sourceSheet": record.source_sheet,
        "sourceRow": record.source_row,
        "lmsLearnerId": str(record.lms_learner_id) if record.lms_learner_id is not None else None,
        "firstName": record.first_name,
        "surname": record.surname,
        "fullName": record.full_name,
        "dateOfBirth": record.date_of_birth,
        "uln": record.uln,
        "qualification": record.qualification,
        "level": record.level,
        "startDate": record.start_date,
        "practicalEndDate": record.practical_end_date,
        "apprenticeshipEndDate": record.apprenticeship_end_date or (authoritative or {}).get("apprenticeshipEndDate", ""),
        "plannedGatewayDate": record.planned_gateway_date or (authoritative or {}).get("plannedGatewayDate", ""),
        "plannedEpaDate": record.planned_epa_date or (authoritative or {}).get("plannedEpaDate", ""),
        "postcode": postcode,
        "operational": operational,
        "observer": record.observer,
        "reviewedBy": reviewer_label,
        "notes": record.notes,
        "raw": raw,
        "version": record.version,
        "updatedBy": record.updated_by,
        "reviewedAt": record.reviewed_at.isoformat() if record.reviewed_at else None,
        "createdAt": record.created_at.isoformat() if record.created_at else None,
        "updatedAt": record.updated_at.isoformat() if record.updated_at else None,
    }
