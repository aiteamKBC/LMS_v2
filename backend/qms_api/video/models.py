import uuid
from django.db import models


class Grant(models.Model):
    """Provisioned locally after checking original audience, staff membership and media rights."""
    actor = models.CharField(max_length=64)
    source = models.CharField(max_length=64)
    original = models.CharField(max_length=64)
    evidence = models.CharField(max_length=250)
    expires = models.DateTimeField()
    can_cut = models.BooleanField(default=False)
    can_review = models.BooleanField(default=False)

    class Meta:
        unique_together = ('actor', 'source')


class Render(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    identity = models.CharField(max_length=64, unique=True)
    source = models.CharField(max_length=64, db_index=True)
    kind = models.CharField(max_length=24)
    version = models.CharField(max_length=64)
    actor = models.CharField(max_length=64)
    selection = models.JSONField()
    state = models.CharField(max_length=24, db_index=True, default='queued')
    attempt = models.UUIDField(null=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    lease = models.DateTimeField(null=True)
    checksum = models.CharField(max_length=64, blank=True)
    captions_hash = models.CharField(max_length=64, blank=True)
    error = models.CharField(max_length=60, blank=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)


class Event(models.Model):
    render = models.ForeignKey(Render, on_delete=models.PROTECT)
    attempt = models.UUIDField(null=True)
    actor = models.CharField(max_length=64)
    event = models.CharField(max_length=24)
    reason = models.TextField(blank=True)
    checksum = models.CharField(max_length=64, blank=True)
    at = models.DateTimeField(auto_now_add=True)
