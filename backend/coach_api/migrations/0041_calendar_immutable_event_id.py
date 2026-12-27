from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("coach_api", "0040_unmatched_attendance_notice"),
    ]

    operations = [
        migrations.AddField(
            model_name="coachcalendarevent",
            name="graph_immutable_event_id",
            field=models.CharField(max_length=255, blank=True),
        ),
    ]
