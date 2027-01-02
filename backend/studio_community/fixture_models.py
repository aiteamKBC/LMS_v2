"""Unmanaged canonical table fixtures for the disposable Community test DB only."""
from django.db import models


class PlacementProgramme(models.Model):
    programme_id = models.CharField(primary_key=True, max_length=64)
    name = models.CharField(max_length=255)
    class Meta:
        app_label = 'studio_community'
        managed = False
        db_table = '"curriculum"."programmes"'


class PlacementCohort(models.Model):
    cohort_id = models.CharField(primary_key=True, max_length=64)
    cohort_name = models.CharField(max_length=255)
    programme_id = models.CharField(max_length=64)
    class Meta:
        app_label = 'studio_community'
        managed = False
        db_table = '"curriculum"."cohorts"'


class PlacementGroup(models.Model):
    group_id = models.CharField(primary_key=True, max_length=64)
    group_name = models.CharField(max_length=255)
    programme_id = models.CharField(max_length=64)
    cohort_id = models.CharField(max_length=64)
    class Meta:
        app_label = 'studio_community'
        managed = False
        db_table = '"curriculum"."groups"'
