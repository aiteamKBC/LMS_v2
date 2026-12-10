"""Compatibility migration: retain dev country calendars and saved holiday choices.

The merge decision keeps multi-country support. Do not normalize saved countries,
delete country caches, or rewrite historical holiday selections.
"""
from django.db import migrations


def retire_manual_holidays(apps, schema_editor):
    return {}


class Migration(migrations.Migration):
    dependencies = [('curriculum_api', '0092_england_only_holiday_calendars')]
    operations = []
