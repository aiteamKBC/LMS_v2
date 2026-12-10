"""Join the current calendar/activity history with incoming attendance notices."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('coach_api', '0042_activity_plan_database_events'),
        ('coach_api', '0040_unmatched_attendance_notice'),
    ]
    operations = []
