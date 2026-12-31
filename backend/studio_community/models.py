"""Studio-owned communication records; canonical learner identity stays external."""
import uuid
from django.db import models
from django.db.models import Q, F
from django.utils import timezone


class Community(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    programme_id = models.CharField(max_length=255)
    cohort_id = models.CharField(max_length=128)
    group_id = models.CharField(max_length=128)

    class Meta:
        db_table = '"Learner"."studio_community_community"'
        constraints = [models.UniqueConstraint(fields=['programme_id', 'cohort_id', 'group_id'], name='community_placement')]


class Profile(models.Model):
    learner_id = models.BigIntegerField(primary_key=True)
    display_name = models.CharField(max_length=80)
    has_photo = models.BooleanField(default=False)
    suspended = models.BooleanField(default=False)

    class Meta:
        db_table = '"Learner"."studio_community_profile"'


class Membership(models.Model):
    community = models.ForeignKey(Community, on_delete=models.PROTECT)
    profile = models.ForeignKey(Profile, on_delete=models.PROTECT)
    joined_at = models.DateTimeField(default=timezone.now)
    revoked = models.BooleanField(default=False)

    class Meta:
        db_table = '"Learner"."studio_community_membership"'
        constraints = [models.UniqueConstraint(fields=['community', 'profile'], name='community_member_once')]


class Conversation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    community = models.ForeignKey(Community, on_delete=models.PROTECT)
    kind = models.CharField(max_length=8, choices=[('group', 'Group'), ('private', 'Private')])
    # Zero is the group sentinel; private participant IDs are ordered, positive.
    learner_a = models.BigIntegerField(default=0)
    learner_b = models.BigIntegerField(default=0)

    class Meta:
        db_table = '"Learner"."studio_community_conversation"'
        constraints = [
            models.UniqueConstraint(fields=['community', 'kind', 'learner_a', 'learner_b'], name='community_conversation_once'),
            models.CheckConstraint(condition=Q(kind='group', learner_a=0, learner_b=0) | (Q(kind='private', learner_a__gt=0) & Q(learner_b__gt=F('learner_a'))), name='community_conversation_shape'),
        ]


class Message(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.PROTECT, related_name='messages')
    sender = models.ForeignKey(Profile, on_delete=models.PROTECT)
    sender_name = models.CharField(max_length=80)
    body = models.TextField(max_length=4000)
    client_id = models.UUIDField()
    created_at = models.DateTimeField(default=timezone.now)
    hidden = models.BooleanField(default=False)

    class Meta:
        db_table = '"Learner"."studio_community_message"'
        constraints = [models.UniqueConstraint(fields=['sender', 'client_id'], name='community_send_once')]
        indexes = [models.Index(fields=['conversation', 'id'], name='community_history'), models.Index(fields=['sender', 'created_at'], name='community_send_rate')]


class ReadCursor(models.Model):
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE)
    profile = models.ForeignKey(Profile, on_delete=models.CASCADE)
    message_id = models.BigIntegerField(default=0)

    class Meta:
        db_table = '"Learner"."studio_community_readcursor"'
        constraints = [models.UniqueConstraint(fields=['conversation', 'profile'], name='community_read_once')]


class Report(models.Model):
    message = models.ForeignKey(Message, on_delete=models.PROTECT)
    reporter = models.ForeignKey(Profile, on_delete=models.PROTECT)
    reason = models.CharField(max_length=500)
    created_at = models.DateTimeField(default=timezone.now)
    resolved = models.BooleanField(default=False)

    class Meta:
        db_table = '"Learner"."studio_community_report"'
        constraints = [models.UniqueConstraint(fields=['message', 'reporter'], name='community_report_once')]
