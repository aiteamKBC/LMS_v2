"""Build an inspectable candidate graph in memory. Never apply operations.

The original migration files and live model declarations remain authoritative
until supported deployment histories have passed the compatibility gate.
"""
import copy
from pathlib import Path

from django.db import migrations, models
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
from django.db.models.fields import NOT_PROVIDED

from .existing_index import ExistingPostgresIndex


PENDING = tuple('''0027_attendance_profile_links
0028_coaching_recording_job
0029_coaching_calendar_index
0030_coaching_completion_reminders
0031_merge_coaching_features
0032_aptem_actual_session_claim_integrity
0033_aptem_imported_meeting_ownership
0034_merge_attendance_profile_links
0034_review_attendance_link
0035_review_attendance_expected_person
0036_merge_attendance_profile_and_expected_person
0037_allow_pending_absence_catchup
0038_review_booking_reschedule
0039_review_reschedule_evidence
0040_rename_learner_identity_fields
0040_unmatched_attendance_notice
0041_calendar_canonical_owner
0042_activity_plan_database_events
0043_merge_unmatched_attendance
0044_coach_absence_canonical_owner
0045_normalize_remaining_coach_state
0046_owner_coach_model_state'''.split())
KEYS = frozenset(('coach_api', name) for name in PENDING)
CANDIDATE = ('coach_api', '0047_canonical_state_PROPOSAL')


class CompatibilityBlocked(ValueError):
    pass


def check_history(applied):
    collisions = sorted(KEYS.intersection(map(tuple, applied)))
    if collisions:
        raise CompatibilityBlocked('Applied candidate predecessor(s): ' + ', '.join(n for _, n in collisions))


def proposed_models_source(source):
    """Reviewable runtime patch, deliberately not applied to models.py."""
    changes = [
        ('from django.db import models\n', 'from django.db import models\nfrom .reconciliation_db03.existing_index import ExistingPostgresIndex\n'),
        ('name="coach_imported_review_owner_event_unique"', 'name="imported_review_coach_event_uniq"'),
        ('            models.UniqueConstraint(\n                models.F("owner_coach"), models.F("event_key"),\n                name="coach_imported_review_owner_event_ci_unique",\n            ),\n', ''),
        ('name="coach_color_pref_owner_scope_key_uniq"', 'name="coach_color_pref_coach_scope_key_uniq"'),
        ('models.Index(fields=["owner_coach", "status", "-session_date"], name="coach_abs_owner_status_idx")', 'ExistingPostgresIndex(fields=["owner_coach", "status", "-session_date"], name="coach_absence_report_coach_idx")'),
        ('models.Index(fields=["learner_profile_id", "-session_date"], name="coach_abs_learner_date_idx")', 'ExistingPostgresIndex(fields=["learner_profile_id", "-session_date"], name="coach_absence_canonical_learner_idx")'),
        ('name="coach_manual_att_owner_idx"', 'name="coach_manual_coach_learner_idx"'),
        ('        indexes = [\n            models.Index(fields=["owner_coach", "scope"], name="coach_color_owner_scope_idx"),\n        ]\n', ''),
    ]
    for before, after in changes:
        if before not in source:
            raise CompatibilityBlocked('Model source changed; review replacement: ' + before[:90])
        source = source.replace(before, after)
    # The physical calendar still uses integer. All other reviewed Coach
    # learner identity columns below it use bigint; never infer uniform types.
    boundary = source.index('class ReviewBookingReschedule(')
    source = source[:boundary] + source[boundary:].replace(
        'learner_profile_id = models.IntegerField(', 'learner_profile_id = models.BigIntegerField(')
    start = source.index('class MigratedReviewSignature(')
    end = source.index('\nclass MigratedReviewDocument(', start)
    part = source[start:end].replace('on_delete=models.PROTECT,\n        related_name="+",', 'on_delete=models.SET_NULL,\n        related_name="+",')
    old = 'constraints = [models.UniqueConstraint(fields=["overlay", "role"], name="coach_migrated_signature_role_unique")]'
    new = '''constraints = [
            models.UniqueConstraint(fields=["overlay", "role"], name="coach_migrated_signature_role_unique"),
            models.CheckConstraint(
                condition=models.Q(signer_account_link__isnull=True)
                | models.Q(signer_account_link=models.F("signer_account_id")),
                name="coach_signature_account_snapshot_ck",
            ),
        ]'''
    if old not in part:
        raise CompatibilityBlocked('Signature model changed')
    source = source[:start] + part.replace(old, new) + source[end:]
    for name in ('UnmatchedAttendanceNotice', 'UnmatchedAttendanceSettings'):
        start = source.index('class ' + name + '(')
        pos = source.index('    class Meta:\n', start) + len('    class Meta:\n')
        source = source[:pos] + '        managed = False  # Existing optional storage only; provisioning is deferred.\n' + source[pos:]
    return source


def canonical_target(state):
    state = state.clone()
    for (app, name), model in state.models.items():
        if app != 'coach_api':
            continue
        model.options.setdefault('indexes', [])
        model.options.setdefault('constraints', [])
        field = model.fields.get('learner_profile_id')
        if field is not None and type(field) is models.IntegerField and name != 'coachcalendarevent':
            _, _, args, kwargs = field.deconstruct()
            model.fields['learner_profile_id'] = models.BigIntegerField(*args, **kwargs)
    def model(name):
        return state.models['coach_api', name]
    signature = model('migratedreviewsignature')
    signature.fields['signer_account_link'] = signature.fields['signer_account_link'].clone()
    signature.fields['signer_account_link'].remote_field.on_delete = models.SET_NULL
    signature.options['constraints'] = [*signature.options.get('constraints', []), models.CheckConstraint(
        condition=models.Q(signer_account_link__isnull=True) | models.Q(signer_account_link=models.F('signer_account_id')),
        name='coach_signature_account_snapshot_ck')]
    overlay = model('importedreviewinstance')
    overlay.options['constraints'] = [copy.deepcopy(c) for c in overlay.options['constraints']
        if c.name != 'coach_imported_review_owner_event_ci_unique']
    for constraint in overlay.options['constraints']:
        if constraint.name == 'coach_imported_review_owner_event_unique':
            constraint.name = 'imported_review_coach_event_uniq'
    model('coachabsencereport').options['indexes'] = [
        ExistingPostgresIndex(fields=['owner_coach', 'status', '-session_date'], name='coach_absence_report_coach_idx'),
        ExistingPostgresIndex(fields=['learner_profile_id', '-session_date'], name='coach_absence_canonical_learner_idx'),
    ]
    model('coachmanualattendance').options['indexes'] = [models.Index(
        fields=['owner_coach', 'learner_profile_id', '-session_date'], name='coach_manual_coach_learner_idx')]
    color = model('coachcalendarcolorpreference')
    color.options['indexes'] = []
    color.options['constraints'] = copy.deepcopy(color.options['constraints'])
    for constraint in color.options['constraints']:
        if constraint.name == 'coach_color_pref_owner_scope_key_uniq':
            constraint.name = 'coach_color_pref_coach_scope_key_uniq'
    for name in ('unmatchedattendancenotice', 'unmatchedattendancesettings'):
        model(name).options['managed'] = False
    return state


def build_candidate(applied):
    """Validate a hypothetical graph and return a STATE-ONLY candidate.

    No replaces= declaration: it must never mark old migrations as applied.
    A separately approved schema assertion operation must precede activation.
    """
    check_history(applied)
    original = MigrationLoader(None)
    missing = KEYS.difference(original.disk_migrations)
    if missing:
        raise CompatibilityBlocked('Original migration files changed')
    outside_dependents = [(key, parent) for key, migration in original.disk_migrations.items()
        if key not in KEYS for parent in migration.dependencies if parent in KEYS]
    if outside_dependents:
        raise CompatibilityBlocked('External dependents require an explicit transition: ' + repr(outside_dependents))
    parents = sorted({parent for key in KEYS for parent in original.disk_migrations[key].dependencies if parent not in KEYS})
    parents = [parent for parent in parents if not any(parent != other and
        parent in original.graph.forwards_plan(other) for other in parents)]

    class BaselineLoader(MigrationLoader):
        def load_disk(self):
            super().load_disk()
            for key in KEYS:
                del self.disk_migrations[key]

    baseline = BaselineLoader(None)
    before = baseline.project_state()
    target = canonical_target(original.project_state())
    class StateOnlyQuestioner(NonInteractiveMigrationQuestioner):
        # These operations only describe verified pre-existing columns. Never
        # invent a data default or reuse this questioner for database operations.
        def ask_not_null_addition(self, field_name, model_name):
            return NOT_PROVIDED

        def ask_not_null_alteration(self, field_name, model_name):
            return NOT_PROVIDED

    detector = MigrationAutodetector(before.clone(), target.clone(), StateOnlyQuestioner())
    changes = detector._detect_changes()
    foreign = {app: migrations for app, migrations in changes.items() if app != 'coach_api'}
    if foreign:
        raise CompatibilityBlocked('Unexpected non-Coach state changes: ' + ', '.join(foreign))
    operations = [op for migration in changes.get('coach_api', []) for op in migration.operations]
    candidate = migrations.Migration(CANDIDATE[1], CANDIDATE[0])
    candidate.dependencies = parents
    candidate.operations = [migrations.SeparateDatabaseAndState(state_operations=operations)]

    class CandidateLoader(BaselineLoader):
        def load_disk(self):
            super().load_disk()
            self.disk_migrations[CANDIDATE] = candidate

    proposed = CandidateLoader(None)
    for child in set(map(tuple, applied)).intersection(proposed.graph.nodes):
        absent = set(proposed.graph.forwards_plan(child)).difference(map(tuple, applied))
        if absent:
            raise CompatibilityBlocked('Applied history has missing ancestors: ' + repr(sorted(absent)))
    if proposed.detect_conflicts():
        raise CompatibilityBlocked('Candidate graph conflict: ' + repr(proposed.detect_conflicts()))
    return original, proposed, candidate, target
