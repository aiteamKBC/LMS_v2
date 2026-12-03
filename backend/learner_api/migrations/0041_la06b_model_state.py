"""Reconcile unmanaged learner model state without changing the database."""
import django.db.models.deletion
from django.db import migrations, models

import learner_api.models


class Migration(migrations.Migration):
    dependencies = [('learner_api', '0040_merge_learner_branches')]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[],
            state_operations=[
                migrations.CreateModel(
                    name='LearnerFreeCourseProgressKsb',
                    fields=[
                        ('id', models.BigAutoField(primary_key=True, serialize=False)),
                        ('evidence_key', models.TextField()),
                        ('evidence_origin', models.CharField(max_length=16)),
                        ('ksb_code', models.CharField(max_length=100)),
                        ('ksb_description', models.TextField(blank=True, default='')),
                        ('classification', models.CharField(blank=True, default='', max_length=32)),
                        ('weight', models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True)),
                        ('weight_class', models.CharField(blank=True, default='', max_length=32)),
                        ('source_type', models.CharField(blank=True, default='', max_length=32)),
                        ('source_id', models.TextField(blank=True, default='')),
                        ('mapping_status', models.CharField(max_length=16)),
                        ('is_excluded', models.BooleanField(default=False)),
                        ('exclusion_reason', models.TextField(blank=True, null=True)),
                        ('exclusion_metadata', learner_api.models.SafeJSONField(blank=True, null=True)),
                        ('legacy_definition_snapshot', learner_api.models.SafeJSONField(blank=True, null=True)),
                        ('evidence_accepted', models.BooleanField(default=False)),
                        ('free_course_mapping_id', models.TextField(blank=True, null=True)),
                        ('legacy_progress_id', models.BigIntegerField(blank=True, null=True)),
                        ('legacy_position', models.IntegerField(blank=True, null=True)),
                        ('lineage_metadata', learner_api.models.SafeJSONField(default=dict)),
                        ('created_at', models.DateTimeField(auto_now_add=True)),
                        ('updated_at', models.DateTimeField(auto_now=True)),
                        ('free_course_progress', models.ForeignKey(
                            db_column='free_course_progress_id',
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name='ksb_evidence',
                            to='learner_api.learnerfreecourseprogress',
                        )),
                        ('standard_ksb', models.ForeignKey(
                            blank=True,
                            db_column='standard_ksb_id',
                            null=True,
                            on_delete=django.db.models.deletion.PROTECT,
                            related_name='free_course_progress_links',
                            to='learner_api.ksbdefinition',
                        )),
                    ],
                    options={
                        'db_table': 'Learner"."ksb_learner_free_course_progress',
                        'ordering': ('free_course_progress_id', 'id'),
                        'managed': False,
                    },
                ),
                migrations.DeleteModel(name='ActiveUser'),
                migrations.DeleteModel(name='UnactiveUser'),
                migrations.DeleteModel(name='LearnerAbsence'),
            ],
        ),
    ]
