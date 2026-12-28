"""Join existing dev and main migration histories without changing schema or data."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('engagement_api', '0020_merge_feedback_yes_no_link'),
        ('engagement_api', '0030_worker_clocks'),
    ]
    operations = []
