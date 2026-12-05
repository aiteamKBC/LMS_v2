"""Install the canonical Monthly Actual invalidation contract forward-only."""
from django.db import migrations

from learner_api.monthly_actual_event_contract import install


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0041_la06b_model_state')]

    operations = [
        migrations.RunPython(
            install,
            migrations.RunPython.noop,
            hints={'learner_schema_migration': True},
        ),
    ]
