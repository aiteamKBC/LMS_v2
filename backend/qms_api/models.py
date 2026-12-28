import uuid

from django.db import models


class DeepDiveRecord(models.Model):
    """A normalized learner row imported from the Deep Dive workbook.

    This is deliberately separate from the LMS learner tables: the workbook
    contains operational planning fields that are not authoritative LMS
    fields (for example planned Gateway/EPA dates). ``lms_learner_id`` is an
    optional match, never a foreign key across the enrolment database.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    identity_key = models.CharField(max_length=255, unique=True)
    source_file_name = models.CharField(max_length=255, blank=True)
    source_file_hash = models.CharField(max_length=64, blank=True)
    source_sheet = models.CharField(max_length=128, blank=True)
    source_row = models.PositiveIntegerField(null=True, blank=True)

    lms_learner_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    first_name = models.CharField(max_length=255, blank=True)
    surname = models.CharField(max_length=255, blank=True)
    full_name = models.CharField(max_length=511, blank=True, db_index=True)
    date_of_birth = models.CharField(max_length=32, blank=True)
    uln = models.CharField(max_length=64, blank=True, db_index=True)
    qualification = models.CharField(max_length=255, blank=True)
    level = models.CharField(max_length=64, blank=True)
    start_date = models.CharField(max_length=32, blank=True)
    practical_end_date = models.CharField(max_length=32, blank=True)
    apprenticeship_end_date = models.CharField(max_length=32, blank=True)
    planned_gateway_date = models.CharField(max_length=32, blank=True)
    planned_epa_date = models.CharField(max_length=32, blank=True)
    observer = models.CharField(max_length=255, blank=True)
    reviewed_by = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    operational_overrides = models.JSONField(default=dict, blank=True)
    raw = models.JSONField(default=dict, blank=True)

    version = models.PositiveIntegerField(default=1)
    updated_by = models.CharField(max_length=255, blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "qms_deep_dive_records"
        ordering = ("full_name", "id")
        indexes = [
            models.Index(fields=("source_sheet", "source_row")),
            models.Index(fields=("qualification", "level")),
        ]


class DeepDiveSyncRun(models.Model):
    """One controlled monthly batch copied from enrolment.Created_users."""

    month_key = models.CharField(max_length=7, unique=True)
    source = models.CharField(max_length=64, default="enrolment.Created_users")
    added_count = models.PositiveIntegerField(default=0)
    updated_by = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "qms_deep_dive_sync_runs"
        ordering = ("-month_key",)


class FeedbackFindingState(models.Model):
    """QA follow-up for one completed feedback response; answers stay untouched."""

    response_id = models.PositiveBigIntegerField(unique=True)
    status = models.CharField(max_length=20, default="Open")
    action_plan = models.TextField(blank=True, default="")
    owner = models.CharField(max_length=255, blank=True, default="")
    due_date = models.DateField(null=True, blank=True)
    version = models.PositiveIntegerField(default=0)
    updated_by = models.CharField(max_length=255, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "qms_feedback_finding_states"


class HubAnalysis(models.Model):
    """Immutable successful results. A pilot slot permits at most one submission per form."""

    fingerprint = models.CharField(max_length=64, primary_key=True)
    session_id = models.CharField(max_length=80, db_index=True)
    pilot_slot = models.CharField(max_length=64, unique=True, null=True)
    form_version = models.CharField(max_length=64)
    source_version = models.CharField(max_length=64)
    model = models.CharField(max_length=100)
    prompt_version = models.CharField(max_length=64)
    status = models.CharField(max_length=16, default='queued')
    result = models.JSONField(default=dict)
    error_code = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'qms_hub_analysis'


class HubMaterial(models.Model):
    """Immutable curriculum extracts. Never stores a submission or meeting."""

    fingerprint = models.CharField(max_length=64, primary_key=True)
    programme = models.CharField(max_length=255)
    module = models.CharField(max_length=128)
    week = models.CharField(max_length=128)
    component = models.CharField(max_length=128)
    topic = models.CharField(max_length=8, blank=True)
    kind = models.CharField(max_length=32)
    content = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'qms_hub_material'


class HubLearnerExclusion(models.Model):
    """Internal accounts outside Quality Hub assessments and absence follow-ups."""

    learner_uuid = models.UUIDField(primary_key=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'qms_hub_learner_exclusion'


class HubEventbriteEvent(models.Model):
    """One scheduled Eventbrite occurrence, including events with no registrations."""

    event_id = models.CharField(max_length=64, primary_key=True)
    organization_id = models.CharField(max_length=64, db_index=True)
    title = models.TextField()
    starts_at = models.DateTimeField(db_index=True)
    ends_at = models.DateTimeField()
    status = models.CharField(max_length=64)
    synced_at = models.DateTimeField()

    class Meta:
        db_table = 'qms_hub_eventbrite_event'


class HubEventbriteRegistration(models.Model):
    """A ticket holder's source status. Check-in is independent of Teams attendance."""

    event = models.ForeignKey(HubEventbriteEvent, on_delete=models.PROTECT, related_name='registrations')
    attendee_id = models.CharField(max_length=64)
    name = models.TextField(blank=True)
    email = models.TextField(blank=True)
    status = models.CharField(max_length=64, blank=True)
    checked_in = models.BooleanField(null=True)
    cancelled = models.BooleanField(null=True)
    refunded = models.BooleanField(null=True)
    last_seen_at = models.DateTimeField()

    class Meta:
        db_table = 'qms_hub_eventbrite_registration'
        constraints = [
            models.UniqueConstraint(fields=['event', 'attendee_id'], name='qms_eventbrite_ticket_unique'),
        ]

