"""Read-only ILR lookups (postcode and ULN) for Deep Dive learners."""
from collections import Counter, defaultdict

from django.db import connections
from qms_api.deep_dive.domain.monthly_batch import _postcode_area
from qms_api.deep_dive.domain.record_fields import _raw_text, _text


def _ilr_contact(record):
    """Read a learner's ILR identifiers without copying them into the QMS row."""
    from enrolment_api.models import WizardPlr
    from learner_api.models import EnrolmentUser

    uln = _text(record.uln, 64)
    learner = None
    if record.lms_learner_id is not None:
        learner = EnrolmentUser.all_learners.filter(id=record.lms_learner_id).only("email").first()
        linked_uln = _text(
            WizardPlr.objects.filter(
                learner_kind="apprenticeship", enrolment_id=record.lms_learner_id,
            ).values_list("uln", flat=True).first(), 64,
        )
        if uln and linked_uln and uln != linked_uln:
            return {"uln": None, "postcode": None}
        uln = linked_uln or uln

    email = _text(getattr(learner, "email", "") if learner else _raw_text(record.raw, "email"))
    if not uln and not email:
        return {"uln": None, "postcode": None}

    with connections["enrolment"].cursor() as cursor:
        if uln:
            cursor.execute(
                '''
                select nullif(btrim(uln::text), ''), nullif(btrim(postcode), '')
                from "Audit".ilr_learning_deliveries
                where uln = %s
                order by (nullif(btrim(postcode), '') is not null) desc,
                         updated_at desc nulls last, id desc
                limit 1
                ''',
                [uln],
            )
        else:
            # Shared email addresses must not expose another learner's ILR data.
            cursor.execute(
                '''
                with matches as (
                    select nullif(btrim(uln::text), '') as learner_uln,
                           nullif(btrim(postcode), '') as learner_postcode,
                           updated_at, id
                    from "Audit".ilr_learning_deliveries
                    where lower(btrim(email)) = lower(%s)
                ), unique_identity as (
                    select count(distinct learner_uln) as learner_count from matches
                )
                select learner_uln, learner_postcode
                from matches cross join unique_identity
                where learner_count = 1 and learner_uln is not null
                order by (learner_postcode is not null) desc,
                         updated_at desc nulls last, id desc
                limit 1
                ''',
                [email],
            )
        row = cursor.fetchone()
    return {"uln": row[0], "postcode": row[1]} if row else {"uln": None, "postcode": None}


def _ilr_postcodes_for_learners(learners):
    """Resolve ILR postcodes in bulk, only through unambiguous ULN or email."""
    from enrolment_api.models import WizardPlr

    learner_ids = [learner.id for learner in learners]
    if not learner_ids:
        return {}
    ulns_by_id = defaultdict(set)
    for learner_id, uln in WizardPlr.objects.filter(
        learner_kind="apprenticeship", enrolment_id__in=learner_ids,
    ).values_list("enrolment_id", "uln"):
        if value := _text(uln, 64):
            ulns_by_id[learner_id].add(value)

    emails = Counter(_text(learner.email).casefold() for learner in learners if _text(learner.email))
    wanted_ulns = {value for values in ulns_by_id.values() for value in values}
    if not wanted_ulns and not emails:
        return {}

    by_uln = {}
    by_email = {}
    email_ulns = defaultdict(set)
    with connections["enrolment"].cursor() as cursor:
        cursor.execute(
            '''
            select nullif(btrim(uln), ''), lower(nullif(btrim(email), '')),
                   nullif(btrim(postcode), '')
            from "Audit".ilr_learning_deliveries
            where uln = any(%s) or lower(btrim(email)) = any(%s)
            order by updated_at desc nulls last, id desc
            ''',
            [sorted(wanted_ulns), sorted(emails)],
        )
        for uln, email, postcode in cursor.fetchall():
            if email and uln:
                email_ulns[email].add(uln)
            if not uln or not _postcode_area(postcode):
                continue
            by_uln.setdefault(uln, postcode)
            if email:
                by_email.setdefault(email, (uln, postcode))

    postcodes = {}
    for learner in learners:
        linked_ulns = ulns_by_id.get(learner.id, set())
        if len(linked_ulns) == 1:
            uln = next(iter(linked_ulns))
            if uln in by_uln:
                postcodes[learner.id] = by_uln[uln]
            continue
        if linked_ulns:
            continue
        email = _text(learner.email).casefold()
        if email and emails[email] == 1 and len(email_ulns[email]) == 1 and email in by_email:
            postcodes[learner.id] = by_email[email][1]
    return postcodes
