"""Correct only titles matching the module feedback generator's broken separator."""
from django.db import migrations
from django.db.models import F, Value
from django.db.models.functions import Concat


def repair_titles(apps, schema_editor):
    delivery = apps.get_model('engagement_api', 'FeedbackDelivery')
    for phase, label in (('mid_module', 'Wellbeing'), ('end_module', 'End-module Feedback')):
        delivery.objects.using(schema_editor.connection.alias).filter(
            attendance_source='module_dates',
            occurrence_key=Concat(Value(f'module:{phase}:'), F('module_catalogue_id')),
            session_title=Concat(F('module_name'), Value(f' \u00e2\u20ac\u201d {label}')),
        ).update(session_title=Concat(F('module_name'), Value(f' \u2014 {label}')))


class Migration(migrations.Migration):
    dependencies = [('engagement_api', '0032_satisfaction')]
    operations = [migrations.RunPython(repair_titles, migrations.RunPython.noop)]
