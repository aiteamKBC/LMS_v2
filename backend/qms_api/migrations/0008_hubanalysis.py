from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('qms_api', '0007_feedbackfindingstate')]
    operations = [
        migrations.CreateModel(
            name='HubAnalysis',
            fields=[
                ('fingerprint', models.CharField(max_length=64, primary_key=True, serialize=False)),
                ('session_id', models.CharField(max_length=80, db_index=True)),
                ('pilot_slot', models.CharField(max_length=64, unique=True, null=True)),
                ('form_version', models.CharField(max_length=64)),
                ('source_version', models.CharField(max_length=64)),
                ('model', models.CharField(max_length=100)),
                ('prompt_version', models.CharField(max_length=64)),
                ('status', models.CharField(max_length=16, default='queued')),
                ('result', models.JSONField(default=dict)),
                ('error_code', models.CharField(max_length=64, blank=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
            ],
            options={'db_table': 'qms_hub_analysis'},
        ),
    ]
