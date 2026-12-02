"""Join attendance history, canonical Free Course state and monthly revisions.

Attendance history owns its preference trigger/history table. Canonical state
and monthly/revision storage use separate fields, constraints and functions on
shared learner tables. Their existing prerequisite checks remain authoritative;
this merge does not reconcile externally installed but unrecorded schema.
"""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('learner_api', '0028_attendance_mode_history'),
        ('learner_api', '0033_canonical_free_course_ledger_identity'),
        ('learner_api', '0039_progress_update_revisions'),
    ]

    operations = []
