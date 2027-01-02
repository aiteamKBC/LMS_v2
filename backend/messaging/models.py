"""Chat storage in its own ``messaging`` schema.

People and groups are referenced by id only. Their records stay in the LMS
tables that own them, and access is decided from those on every request.
"""
import uuid

from django.db import models
from django.utils import timezone


class Thread(models.Model):
    GROUP, COACH, PEER = 'group', 'coach', 'peer'

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # One conversation per group or pair: group:<group>, coach:<learner>:<coach>,
    # peer:<group>:<lower learner>:<higher learner>.
    key = models.CharField(max_length=240, unique=True)
    kind = models.CharField(max_length=12)
    group_id = models.CharField(max_length=64, blank=True, db_index=True)
    learner_a = models.BigIntegerField(null=True, db_index=True)
    learner_b = models.BigIntegerField(null=True, db_index=True)
    coach_id = models.BigIntegerField(null=True, db_index=True)
    # Kept here so a conversation list never has to search the messages table.
    last_message_id = models.BigIntegerField(null=True)
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'messaging"."threads'


class Message(models.Model):
    thread = models.ForeignKey(Thread, on_delete=models.PROTECT, related_name='messages', db_index=False)
    account_id = models.BigIntegerField()
    sender_name = models.CharField(max_length=200)
    sender_role = models.CharField(max_length=12)
    body = models.TextField()
    client_id = models.UUIDField()
    # The message this one answers, always in the same conversation.
    reply_to_id = models.BigIntegerField(null=True)
    # Deleted by its sender. The text stays here for complaints; the chat never returns it.
    deleted_at = models.DateTimeField(null=True)
    # So a list of conversations need not look for pictures.
    image_count = models.SmallIntegerField(default=0, db_default=0)
    # A voice message: the stored recording (see voices.py), its length, and a digest of the upload.
    voice_id = models.UUIDField(null=True)
    voice_seconds = models.SmallIntegerField(null=True)
    voice_digest = models.CharField(max_length=64, null=True)
    # A document: the stored file (see files.py), its name and size, and a digest of the upload.
    file_id = models.UUIDField(null=True)
    file_name = models.CharField(max_length=200, null=True)
    file_size = models.IntegerField(null=True)
    file_digest = models.CharField(max_length=64, null=True)
    # Goes up with every change to the reactions, so a client can ignore news that arrives late.
    reactions_version = models.IntegerField(default=0, db_default=0)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'messaging"."messages'
        constraints = [models.UniqueConstraint(fields=['account_id', 'client_id'], name='messaging_message_retry')]
        indexes = [
            models.Index(fields=['thread', 'id'], name='messaging_thread_message'),
            models.Index(fields=['account_id', 'created_at'], name='messaging_sender_recent'),
        ]


class Attachment(models.Model):
    """One picture. The file itself is in the LMS storage: see images.py."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name='images', db_index=False)
    position = models.SmallIntegerField()
    width = models.IntegerField()
    height = models.IntegerField()
    # Of the file as uploaded, to recognise a repeated send.
    digest = models.CharField(max_length=64)

    class Meta:
        db_table = 'messaging"."attachments'
        constraints = [models.UniqueConstraint(fields=['message', 'position'], name='messaging_attachment_order')]


class ReadCursor(models.Model):
    thread = models.ForeignKey(Thread, on_delete=models.CASCADE, db_index=False)
    account_id = models.BigIntegerField()
    message_id = models.BigIntegerField(default=0)
    # Asked for no alerts. Messages still arrive and count as unread.
    muted = models.BooleanField(default=False, db_default=False)
    favourite = models.BooleanField(default=False, db_default=False)

    class Meta:
        db_table = 'messaging"."read_cursors'
        constraints = [models.UniqueConstraint(fields=['thread', 'account_id'], name='messaging_read_cursor')]


class Reaction(models.Model):
    """One person's emoji on a message. Choosing another replaces it."""

    message = models.ForeignKey(Message, on_delete=models.PROTECT, related_name='reactions', db_index=False)
    account_id = models.BigIntegerField()
    name = models.CharField(max_length=200)
    emoji = models.CharField(max_length=16)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'messaging"."reactions'
        constraints = [models.UniqueConstraint(fields=['message', 'account_id'], name='messaging_one_reaction')]


class Photo(models.Model):
    """The current picture of a person (person:<account>) or group (group:<group>). See photos.py."""

    key = models.CharField(max_length=80, primary_key=True)
    photo_id = models.UUIDField(unique=True)
    changed_by = models.BigIntegerField()
    changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'messaging"."photos'


class Block(models.Model):
    """One learner stopping private messages with another, by enrolment id."""

    blocker_id = models.BigIntegerField()
    blocked_id = models.BigIntegerField(db_index=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        db_table = 'messaging"."blocks'
        constraints = [models.UniqueConstraint(fields=['blocker_id', 'blocked_id'], name='messaging_one_block')]


class Report(models.Model):
    REASONS = ('bullying', 'inappropriate', 'spam', 'safety', 'other')

    message = models.ForeignKey(Message, on_delete=models.PROTECT, db_index=False)
    account_id = models.BigIntegerField()
    reporter_name = models.CharField(max_length=200)
    reason = models.CharField(max_length=20)
    note = models.CharField(max_length=500, blank=True)
    # The text as it was when reported.
    body = models.TextField()
    created_at = models.DateTimeField(default=timezone.now)
    closed_at = models.DateTimeField(null=True)
    closed_by = models.BigIntegerField(null=True)

    class Meta:
        db_table = 'messaging"."reports'
        constraints = [models.UniqueConstraint(fields=['message', 'account_id'], name='messaging_one_report')]
