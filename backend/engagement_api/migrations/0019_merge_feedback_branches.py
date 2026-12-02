"""Join identity/outbox history with the independent attendee feedback branch.

The identity branch changes unmanaged model field names; the attendee branch
adds different fields and tables. Shared outbox ancestors run only once.
The CLI still applies pending ancestors and retains all their checks.
"""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('engagement_api', '0016_merge_engagement_outbox'),
        ('engagement_api', '0018_attendee_email_settings'),
    ]

    operations = []
