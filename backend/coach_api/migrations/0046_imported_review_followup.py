from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('coach_api', '0045_normalize_remaining_coach_state')]
    operations = [migrations.AddField(
        model_name='importedreviewinstance', name='followup',
        field=models.JSONField(default=dict, blank=True, editable=False),
    )]
