"""Join review automation and evidence tracking without changing either schema."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('coach_api', '0043_review_automation'),
        ('coach_api', '0043_review_meeting_evidence_link'),
    ]

    operations = []
