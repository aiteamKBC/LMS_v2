"""Keep the shared booking grant migration alongside the dev learner history."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("learner_api", "0048_plan_assignment_retirement"),
        ("learner_api", "0029_assignment_booking_exemptions"),
    ]
    operations = []
