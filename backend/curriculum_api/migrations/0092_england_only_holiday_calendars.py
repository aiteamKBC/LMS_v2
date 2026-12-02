"""Compatibility migration: retain dev country calendars and saved holiday choices.

The merge decision keeps multi-country support. Do not normalize saved countries,
delete country caches, or rewrite historical holiday selections.
"""
from django.db import migrations


def use_england_calendars(apps, schema_editor):
    return {}


class Migration(migrations.Migration):
    dependencies = [('curriculum_api', '0091_module_week_boundary_mode')]
    operations = []
