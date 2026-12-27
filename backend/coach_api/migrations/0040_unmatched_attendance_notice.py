from django.db import migrations, models
from django.utils import timezone


def start_delivery(apps, schema_editor):
    apps.get_model('coach_api', 'UnmatchedAttendanceSettings').objects.using(
        schema_editor.connection.alias).get_or_create(pk=1, defaults={'starts_at': timezone.now()})


class Migration(migrations.Migration):
    dependencies = [('coach_api', '0039_review_reschedule_evidence')]
    operations = [migrations.CreateModel(
        name='UnmatchedAttendanceNotice',
        fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('occurrence_id', models.CharField(max_length=128)),
            ('series_id', models.CharField(max_length=128)),
            ('session_number', models.PositiveIntegerField()),
            ('module_ids', models.JSONField(default=list)),
            ('coach_email', models.EmailField(max_length=320)),
            ('state', models.CharField(default='pending', max_length=16)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('attempted_at', models.DateTimeField(null=True)),
            ('sent_at', models.DateTimeField(null=True)),
            ('error_code', models.CharField(blank=True, max_length=64)),
        ],
        options={
            'db_table': 'Coach"."unmatched_attendance_notice',
            'constraints': [models.UniqueConstraint(fields=('occurrence_id', 'coach_email'), name='coach_unmatched_notice_once')],
            'indexes': [models.Index(fields=['state', 'created_at'], name='coach_unmatched_pending')],
        },
    ), migrations.CreateModel(
        name='UnmatchedAttendanceSettings',
        fields=[('id', models.PositiveSmallIntegerField(default=1, primary_key=True, serialize=False)),
                ('starts_at', models.DateTimeField())],
        options={'db_table': 'Coach"."unmatched_attendance_settings'},
    ), migrations.RunPython(start_delivery, migrations.RunPython.noop)]
