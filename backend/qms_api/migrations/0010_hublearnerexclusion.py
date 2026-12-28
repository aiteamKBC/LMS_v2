from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('qms_api', '0009_hubmaterial')]
    operations = [
        migrations.CreateModel(
            name='HubLearnerExclusion',
            fields=[
                ('learner_uuid', models.UUIDField(primary_key=True, serialize=False)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
            ],
            options={'db_table': 'qms_hub_learner_exclusion'},
        ),
    ]
