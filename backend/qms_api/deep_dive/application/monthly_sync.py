"""Copy this month's Created_users batch into Deep Dive (idempotent per identity key)."""
from django.db import transaction
from django.utils import timezone
from qms_api.deep_dive.domain.monthly_batch import _created_user_values, _monthly_sync_selection
from qms_api.deep_dive.infrastructure.ilr_reads import _ilr_postcodes_for_learners
from qms_api.models import DeepDiveRecord, DeepDiveSyncRun


def _sync_created_users(month_key, actor):
    """Copy up to 30 learners of any programme status into this month's batch."""
    from learner_api.models import EnrolmentUser

    with transaction.atomic():
        existing_run = DeepDiveSyncRun.objects.select_for_update().filter(month_key=month_key).first()
        learners = list(EnrolmentUser.all_learners.only(
            "id", "learner_type", "username", "email", "reference_number", "date_of_birth",
            "programme_status", "learner_start_date", "learner_end_date", "start_date", "end_date",
            "practical_period_end_date", "apprenticeship_end_date",
        ))
        existing_ids = {str(value) for value in DeepDiveRecord.objects.filter(lms_learner_id__isnull=False).values_list("lms_learner_id", flat=True)}
        month_start = timezone.localtime().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        next_month = month_start.month % 12 + 1
        next_year = month_start.year + (month_start.month == 12)
        month_end = month_start.replace(year=next_year, month=next_month)
        monthly_ids = set(DeepDiveRecord.objects.filter(
            source_sheet="Created_users", lms_learner_id__isnull=False,
            created_at__gte=month_start, created_at__lt=month_end,
        ).values_list("lms_learner_id", flat=True))
        postcodes = _ilr_postcodes_for_learners(learners)
        candidates, remaining, slots = _monthly_sync_selection(learners, existing_ids, monthly_ids, postcodes)
        if existing_run and not slots:
            return existing_run, [], remaining, True

        added = []
        for learner in candidates:
            values = _created_user_values(learner)
            identity_key = values.pop("identity_key")
            record, created = DeepDiveRecord.objects.update_or_create(identity_key=identity_key, defaults={**values, "updated_by": actor})
            if created:
                added.append(record)
        if existing_run:
            run = existing_run
            run.added_count += len(added)
            run.updated_by = actor
            run.save(update_fields=["added_count", "updated_by"])
        else:
            run = DeepDiveSyncRun.objects.create(month_key=month_key, added_count=len(added), updated_by=actor)
    return run, added, remaining, False
