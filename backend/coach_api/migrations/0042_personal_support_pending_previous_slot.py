from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("coach_api", "0041_calendar_immutable_event_id"),
    ]

    operations = [
        migrations.AddField(
            model_name="coachcalendarevent",
            name="pending_previous_date",
            field=models.DateField(null=True, blank=True),
        ),
        migrations.AddField(
            model_name="coachcalendarevent",
            name="pending_previous_time",
            field=models.TimeField(null=True, blank=True),
        ),
        migrations.AddField(
            model_name="coachcalendarevent",
            name="pending_previous_duration_minutes",
            field=models.PositiveIntegerField(null=True, blank=True),
        ),
    ]
