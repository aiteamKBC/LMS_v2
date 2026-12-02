"""Join incoming calendar history with dev; retain multi-country support."""
from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ('curriculum_api', '0101_module_hours_workflows'),
        ('curriculum_api', '0093_official_england_holidays_only'),
    ]
    operations = []
