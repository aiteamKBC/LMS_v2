"""Join presentation preferences with the existing canonical learner history."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('learner_api', '0054_monthly_signature_progress_refs'),
        ('learner_api', '0031_learner_presentation_settings'),
    ]
    operations = []
