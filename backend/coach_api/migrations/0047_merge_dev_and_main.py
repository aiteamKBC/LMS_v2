"""Join existing dev and main migration histories without changing schema or data."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('coach_api', '0044_merge_review_automation'),
        ('coach_api', '0044_merge_review_automation_and_evidence'),
        ('coach_api', '0046_imported_review_followup'),
        ('coach_api', '0046_owner_coach_model_state'),
    ]
    operations = []
