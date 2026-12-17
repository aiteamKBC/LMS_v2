from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('coach_api', '0042_personal_support_pending_previous_slot')]
    operations = [migrations.CreateModel(
        name='ReviewMeetingEvidenceLink',
        fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('review_key', models.CharField(max_length=255, unique=True)),
            ('review_instance_id', models.CharField(blank=True, max_length=128, null=True, unique=True)),
            ('learner_id', models.IntegerField()),
            ('owner_email', models.EmailField(max_length=320)),
            ('occurrence_key', models.CharField(max_length=96, unique=True)),
            ('calendar_key', models.CharField(max_length=96, unique=True)),
            ('context', models.JSONField()),
            ('linked_by_admin_id', models.BigIntegerField(blank=True, null=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
        ],
        options={'db_table': 'Coach"."review_meeting_evidence'},
    )]
