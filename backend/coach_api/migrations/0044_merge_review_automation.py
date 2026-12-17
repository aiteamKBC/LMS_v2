"""Join review automation with the current dev migration history."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('coach_api', '0043_merge_unmatched_attendance'),
        ('coach_api', '0043_review_automation'),
    ]
    operations = []
