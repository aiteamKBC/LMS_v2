"""Align the remaining Coach migration state with the normalized schema.

Older migration histories persisted copied coach identities.  Resolve those
copies to exactly one canonical coach before retiring them; never choose an
owner by default.  The operation is deliberately idempotent so databases that
already have the normalized physical schema can safely record this migration.
"""
from django.db import migrations, models
import django.db.models.deletion


OWNER_TABLES = {
    "coach_attendance_adjustment": ("coach_adjustment_coach_fk", ("learner_profile_link_id",)),
    "coach_calendar_color_preference": ("coach_color_pref_coach_fk", ()),
    "coach_manual_attendance": (
        "coach_manual_coach_fk",
        ("enrolment_id", "enrolment_link_id", "learner_email", "learner_name", "learner_profile_link_id"),
    ),
    "coach_imported_meeting_ownership": ("imported_meeting_coach_fk", ()),
    "coach_imported_review_instance": ("imported_review_coach_fk", ()),
    "coach_review_reschedule": ("coach_reschedule_coach_fk", ()),
}

LEARNER_FK_NAMES = {
    "coach_attendance_adjustment": "coach_adjustment_learner_fk",
    "coach_manual_attendance": "coach_manual_learner_fk",
    "coach_imported_meeting_ownership": "imported_meeting_learner_fk",
    "coach_imported_review_instance": "imported_review_learner_fk",
    "coach_review_reschedule": "coach_reschedule_learner_fk",
}

OBSOLETE_TABLES = (
    "coaching_completion_reminder",
    "coaching_completion_digest",
    "coaching_completion_session",
    "coach_dashboard_snapshot",
)


def _table(table):
    return f'"Coach".{table}'


def _columns(cursor, table):
    cursor.execute(
        """SELECT column_name FROM information_schema.columns
             WHERE table_schema='Coach' AND table_name=%s""",
        [table],
    )
    return {row[0] for row in cursor.fetchall()}


def _exists(cursor, table):
    cursor.execute("SELECT to_regclass(%s)", [_table(table)])
    return cursor.fetchone()[0] is not None


def _drop_column_constraints(cursor, schema_editor, table, columns):
    if not columns:
        return
    cursor.execute(
        """SELECT DISTINCT constraint_name
             FROM information_schema.constraint_column_usage
            WHERE table_schema='Coach' AND table_name=%s
              AND column_name=ANY(%s)""",
        [table, list(columns)],
    )
    quote = schema_editor.connection.ops.quote_name
    for (name,) in cursor.fetchall():
        cursor.execute(f"ALTER TABLE {_table(table)} DROP CONSTRAINT IF EXISTS {quote(name)}")


def _drop_foreign_keys(cursor, schema_editor, table, column):
    cursor.execute(
        """SELECT c.conname
             FROM pg_constraint c
             JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=ANY(c.conkey)
            WHERE c.conrelid=to_regclass(%s) AND c.contype='f' AND a.attname=%s""",
        [_table(table), column],
    )
    quote = schema_editor.connection.ops.quote_name
    for (name,) in cursor.fetchall():
        cursor.execute(f"ALTER TABLE {_table(table)} DROP CONSTRAINT {quote(name)}")


def _add_and_resolve_coach(cursor, table):
    columns = _columns(cursor, table)
    if "coach_id" not in columns:
        cursor.execute(f"ALTER TABLE {_table(table)} ADD COLUMN coach_id varchar(255)")
        columns.add("coach_id")

    cursor.execute(f"SELECT count(*) FROM {_table(table)} WHERE coach_id IS NULL")
    missing = cursor.fetchone()[0]
    if missing:
        if "owner_email" not in columns:
            raise RuntimeError(
                f"{table} has {missing} row(s) without a canonical coach or legacy owner identity."
            )
        cursor.execute(
            f"""SELECT count(*) FROM {_table(table)} owned
                 WHERE owned.coach_id IS NULL
                   AND (SELECT count(*) FROM curriculum.coaches coach
                         WHERE lower(btrim(coach.email))=lower(btrim(owned.owner_email))) <> 1"""
        )
        unresolved = cursor.fetchone()[0]
        if unresolved:
            raise RuntimeError(
                f"{table} has {unresolved} owner(s) that do not resolve to exactly one canonical coach."
            )
        cursor.execute(
            f"""UPDATE {_table(table)} owned SET coach_id=coach.id
                  FROM curriculum.coaches coach
                 WHERE owned.coach_id IS NULL
                   AND lower(btrim(coach.email))=lower(btrim(owned.owner_email))"""
        )

    cursor.execute(
        f"""SELECT count(*) FROM {_table(table)} owned
             LEFT JOIN curriculum.coaches coach ON coach.id=owned.coach_id
            WHERE owned.coach_id IS NULL OR coach.id IS NULL"""
    )
    invalid = cursor.fetchone()[0]
    if invalid:
        raise RuntimeError(f"{table} has {invalid} invalid canonical coach owner(s).")


def _replace_canonical_guards(cursor):
    cursor.execute(
        """SELECT to_regprocedure('"Coach".aptem_actual_session_claim_guard()') IS NOT NULL"""
    )
    if cursor.fetchone()[0]:
        cursor.execute(
            r'''CREATE OR REPLACE FUNCTION "Coach".aptem_actual_session_claim_guard()
                RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
                DECLARE prior jsonb; incoming jsonb;
                BEGIN
                  IF TG_OP='DELETE' THEN
                    IF OLD.meeting_intelligence ? 'actualSession' THEN
                      RAISE EXCEPTION 'An Actual Session claim reserves historical provider identity.'
                        USING ERRCODE='23514';
                    END IF;
                    RETURN OLD;
                  END IF;
                  incoming := NEW.meeting_intelligence -> 'actualSession';
                  IF TG_OP='INSERT' THEN
                    IF incoming IS NOT NULL THEN
                      RAISE EXCEPTION 'An Actual Session claim requires an existing Review.'
                        USING ERRCODE='23514';
                    END IF;
                    RETURN NEW;
                  END IF;
                  prior := OLD.meeting_intelligence -> 'actualSession';
                  IF prior IS NOT NULL THEN
                    IF incoming IS DISTINCT FROM prior
                       OR NEW.source_review_id IS DISTINCT FROM OLD.source_review_id
                       OR NEW.learner_id IS DISTINCT FROM OLD.learner_id
                       OR NEW.event_key IS DISTINCT FROM OLD.event_key THEN
                      RAISE EXCEPTION 'An Actual Session claim cannot be changed or transferred.'
                        USING ERRCODE='23514';
                    END IF;
                  ELSIF incoming IS NOT NULL THEN
                    IF NEW.status NOT IN ('scheduled','in-progress')
                       OR NOT EXISTS (
                         SELECT 1 FROM curriculum.coaches coach
                          WHERE coach.id=NEW.coach_id
                            AND lower(coach.email)=lower(incoming ->> 'ownerEmail')
                       ) THEN
                      RAISE EXCEPTION 'An Actual Session claim requires an owned editable Review.'
                        USING ERRCODE='23514';
                    END IF;
                  END IF;
                  RETURN NEW;
                END $guard$'''
        )

    cursor.execute(
        """SELECT to_regprocedure('"Coach".aptem_imported_meeting_owner_guard()') IS NOT NULL"""
    )
    if cursor.fetchone()[0]:
        cursor.execute(
            r'''CREATE OR REPLACE FUNCTION "Coach".aptem_imported_meeting_owner_guard()
                RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$
                BEGIN
                  IF TG_OP='DELETE' THEN
                    RAISE EXCEPTION 'Verified meeting ownership cannot be deleted.' USING ERRCODE='23514';
                  END IF;
                  IF TG_OP='UPDATE' AND (
                       NEW.source_review_id IS DISTINCT FROM OLD.source_review_id
                    OR NEW.learner_id IS DISTINCT FROM OLD.learner_id
                    OR NEW.review_event_key IS DISTINCT FROM OLD.review_event_key
                    OR NEW.calendar_event_id IS DISTINCT FROM OLD.calendar_event_id
                    OR NEW.tenant_id IS DISTINCT FROM OLD.tenant_id
                    OR NEW.organizer_id IS DISTINCT FROM OLD.organizer_id
                    OR NEW.online_meeting_id IS DISTINCT FROM OLD.online_meeting_id
                    OR NEW.graph_event_id IS DISTINCT FROM OLD.graph_event_id
                    OR NEW.provenance IS DISTINCT FROM OLD.provenance
                    OR NEW.verified_at IS DISTINCT FROM OLD.verified_at
                    OR NEW.coach_id IS DISTINCT FROM OLD.coach_id
                    OR (OLD.state='cancelled' AND NEW.state<>'cancelled')
                  ) THEN
                    RAISE EXCEPTION 'Verified meeting ownership cannot be transferred or replaced.'
                      USING ERRCODE='23514';
                  END IF;
                  IF NOT EXISTS (
                       SELECT 1 FROM "Learner".reviews source
                        WHERE source.id=NEW.source_review_id
                          AND source.learner_id=NEW.learner_id
                          AND 'imported-review:' || source.aptem_review_id::text=NEW.review_event_key
                     ) OR NOT EXISTS (
                       SELECT 1 FROM "Learner".coach_calendar_event event
                        WHERE event.id=NEW.calendar_event_id
                          AND event.learner_id=NEW.learner_id
                          AND event.event_key=NEW.review_event_key
                          AND event.owner_coach_id=NEW.coach_id
                          AND event.graph_event_id=NEW.graph_event_id
                     ) OR (NEW.overlay_id IS NOT NULL AND NOT EXISTS (
                       SELECT 1 FROM "Coach".coach_imported_review_instance overlay
                        WHERE overlay.id=NEW.overlay_id
                          AND overlay.source_review_id=NEW.source_review_id
                          AND overlay.learner_id=NEW.learner_id
                          AND overlay.event_key=NEW.review_event_key
                          AND overlay.coach_id=NEW.coach_id
                     )) THEN
                    RAISE EXCEPTION 'Verified meeting ownership association is inconsistent.'
                      USING ERRCODE='23514';
                  END IF;
                  RETURN NEW;
                END $guard$'''
        )


def _validate_learner(cursor, table):
    columns = _columns(cursor, table)
    if "learner_id" not in columns:
        raise RuntimeError(f"{table} is missing its canonical learner identity.")
    if "learner_profile_link_id" in columns:
        cursor.execute(
            f"""SELECT count(*) FROM {_table(table)}
                 WHERE learner_profile_link_id IS NOT NULL
                   AND learner_profile_link_id<>learner_id"""
        )
        conflicting = cursor.fetchone()[0]
        if conflicting:
            raise RuntimeError(
                f"{table} has {conflicting} conflicting canonical learner link(s)."
            )
    cursor.execute(
        f"""SELECT count(*) FROM {_table(table)} owned
             LEFT JOIN "Learner".learners learner ON learner.id=owned.learner_id
            WHERE owned.learner_id IS NULL OR learner.id IS NULL"""
    )
    invalid = cursor.fetchone()[0]
    if invalid:
        raise RuntimeError(f"{table} has {invalid} invalid canonical learner owner(s).")


def _ensure_fk(cursor, schema_editor, table, column, name, target, *, nullable=False):
    _drop_foreign_keys(cursor, schema_editor, table, column)
    if not nullable:
        cursor.execute(f"ALTER TABLE {_table(table)} ALTER COLUMN {column} SET NOT NULL")
    cursor.execute(
        f"ALTER TABLE {_table(table)} ADD CONSTRAINT {name} "
        f"FOREIGN KEY ({column}) REFERENCES {target}(id) ON DELETE RESTRICT"
    )


def _retire_legacy_columns(cursor, schema_editor, table, extra_columns):
    columns = _columns(cursor, table)
    retired = {"owner_email"} | (set(extra_columns) & columns)
    retired &= columns
    _drop_column_constraints(cursor, schema_editor, table, retired)
    quote = schema_editor.connection.ops.quote_name
    for column in sorted(retired):
        cursor.execute(f"ALTER TABLE {_table(table)} DROP COLUMN {quote(column)}")


def _normalize_signature_account(cursor, schema_editor):
    table = "coach_migrated_review_signature"
    columns = _columns(cursor, table)
    if "signer_account_link_id" not in columns:
        cursor.execute(f"ALTER TABLE {_table(table)} ADD COLUMN signer_account_link_id bigint")
    cursor.execute(
        f"""UPDATE {_table(table)} signature SET signer_account_link_id=account.id
              FROM login."Login_accounts" account
             WHERE signature.signer_account_link_id IS NULL
               AND account.id=signature.signer_account_id"""
    )
    cursor.execute(
        f"""SELECT count(*) FROM {_table(table)} signature
             LEFT JOIN login."Login_accounts" account
               ON account.id=signature.signer_account_link_id
            WHERE signature.signer_account_link_id IS NOT NULL
              AND (account.id IS NULL OR signature.signer_account_link_id<>signature.signer_account_id)"""
    )
    invalid = cursor.fetchone()[0]
    if invalid:
        raise RuntimeError(f"{invalid} migrated signature account link(s) are invalid.")
    _drop_foreign_keys(cursor, schema_editor, table, "signer_account_link_id")
    cursor.execute(
        f"""ALTER TABLE {_table(table)}
             ADD CONSTRAINT coach_signature_account_link_fk
             FOREIGN KEY (signer_account_link_id) REFERENCES login."Login_accounts"(id)
             ON DELETE RESTRICT"""
    )
    cursor.execute(
        f"ALTER TABLE {_table(table)} DROP CONSTRAINT IF EXISTS coach_signature_account_snapshot_ck"
    )
    cursor.execute(
        f"""ALTER TABLE {_table(table)} ADD CONSTRAINT coach_signature_account_snapshot_ck
             CHECK (signer_account_link_id IS NULL OR signer_account_link_id=signer_account_id)"""
    )


def _canonical_indexes_and_constraints(cursor):
    cursor.execute('DROP INDEX IF EXISTS "Coach".coach_color_owner_scope_idx')
    cursor.execute(
        'CREATE INDEX coach_color_owner_scope_idx ON "Coach".coach_calendar_color_preference(coach_id,scope)'
    )
    cursor.execute('DROP INDEX IF EXISTS "Coach".coach_manual_att_owner_idx')
    cursor.execute(
        'CREATE INDEX coach_manual_att_owner_idx ON "Coach".coach_manual_attendance(coach_id,learner_id,session_date DESC)'
    )
    for table, old, new in (
        ("coach_calendar_color_preference", "coach_color_pref_coach_scope_key_uniq", "coach_color_pref_owner_scope_key_uniq"),
        ("coach_imported_review_instance", "imported_review_coach_event_uniq", "coach_imported_review_owner_event_unique"),
    ):
        cursor.execute(
            "SELECT 1 FROM pg_constraint WHERE conrelid=to_regclass(%s) AND conname=%s",
            [_table(table), new],
        )
        if cursor.fetchone() is None:
            cursor.execute(
                "SELECT 1 FROM pg_constraint WHERE conrelid=to_regclass(%s) AND conname=%s",
                [_table(table), old],
            )
            if cursor.fetchone() is not None:
                cursor.execute(f'ALTER TABLE {_table(table)} RENAME CONSTRAINT "{old}" TO "{new}"')
            elif table == "coach_calendar_color_preference":
                cursor.execute(
                    f"ALTER TABLE {_table(table)} ADD CONSTRAINT {new} UNIQUE (coach_id,scope,scope_key)"
                )
            else:
                cursor.execute(
                    f"ALTER TABLE {_table(table)} ADD CONSTRAINT {new} UNIQUE (coach_id,event_key)"
                )


def _drop_empty_obsolete_tables(cursor):
    for table in OBSOLETE_TABLES:
        if not _exists(cursor, table):
            continue
        cursor.execute(f"SELECT count(*) FROM {_table(table)}")
        count = cursor.fetchone()[0]
        if count:
            raise RuntimeError(
                f"Refusing to retire {table}: it contains {count} historical row(s)."
            )
        cursor.execute(f"DROP TABLE {_table(table)}")


def normalize_remaining_coach_state(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        raise RuntimeError("Remaining Coach state normalization requires PostgreSQL.")
    with connection.cursor() as cursor:
        cursor.execute("SET LOCAL lock_timeout='5s'")
        for relation in ('curriculum.coaches', '"Learner".learners', 'login."Login_accounts"'):
            cursor.execute("SELECT to_regclass(%s)", [relation])
            if cursor.fetchone()[0] is None:
                raise RuntimeError(f"Required canonical relation {relation} is missing.")
        for table in tuple(OWNER_TABLES) + ("coach_migrated_review_signature",):
            if not _exists(cursor, table):
                raise RuntimeError(f"Required Coach relation {table} is missing.")

        for table in OWNER_TABLES:
            _add_and_resolve_coach(cursor, table)
        _replace_canonical_guards(cursor)

        for table, (coach_fk, extra_columns) in OWNER_TABLES.items():
            if table in LEARNER_FK_NAMES:
                _validate_learner(cursor, table)
            _retire_legacy_columns(cursor, schema_editor, table, extra_columns)
            _ensure_fk(
                cursor, schema_editor, table, "coach_id", coach_fk, "curriculum.coaches"
            )
            if table in LEARNER_FK_NAMES:
                _ensure_fk(
                    cursor,
                    schema_editor,
                    table,
                    "learner_id",
                    LEARNER_FK_NAMES[table],
                    '"Learner".learners',
                )

        _normalize_signature_account(cursor, schema_editor)
        _canonical_indexes_and_constraints(cursor)
        _drop_empty_obsolete_tables(cursor)


class Migration(migrations.Migration):
    atomic = True
    dependencies = [
        ("coach_api", "0044_coach_absence_canonical_owner"),
        ("login", "0003_announcement"),
        ("learner_api", "0042_canonical_monthly_actual_invalidation"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(normalize_remaining_coach_state, migrations.RunPython.noop),
            ],
            state_operations=[
                migrations.DeleteModel("CoachDashboardSnapshot"),
                migrations.RemoveConstraint("coachcalendarcolorpreference", "coach_color_pref_owner_scope_key_uniq"),
                migrations.RemoveConstraint("importedreviewinstance", "coach_imported_review_owner_event_unique"),
                migrations.RemoveConstraint("importedreviewinstance", "coach_imported_review_owner_event_ci_unique"),
                migrations.RemoveIndex("coachcalendarcolorpreference", "coach_color_owner_scope_idx"),
                migrations.RemoveIndex("coachmanualattendance", "coach_manual_att_owner_idx"),
                migrations.RemoveField("coachattendancesourceadjustment", "learner_profile_link"),
                migrations.RemoveField("coachattendancesourceadjustment", "owner_email"),
                migrations.RemoveField("coachcalendarcolorpreference", "owner_email"),
                migrations.RemoveField("coachmanualattendance", "enrolment_id"),
                migrations.RemoveField("coachmanualattendance", "enrolment_link"),
                migrations.RemoveField("coachmanualattendance", "learner_email"),
                migrations.RemoveField("coachmanualattendance", "learner_name"),
                migrations.RemoveField("coachmanualattendance", "learner_profile_link"),
                migrations.RemoveField("coachmanualattendance", "owner_email"),
                migrations.RemoveField("importedmeetingownership", "owner_email"),
                migrations.RemoveField("importedreviewinstance", "owner_email"),
                migrations.RemoveField("reviewbookingreschedule", "owner_email"),
                migrations.AddField(
                    "coachattendancesourceadjustment",
                    "coach",
                    models.ForeignKey(
                        to="learner_api.placementcoach", db_column="coach_id", db_index=False,
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    ),
                ),
                migrations.AddField(
                    "coachcalendarcolorpreference",
                    "coach",
                    models.ForeignKey(
                        to="learner_api.placementcoach", db_column="coach_id", db_index=False,
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    ),
                ),
                migrations.AddField(
                    "coachmanualattendance",
                    "coach",
                    models.ForeignKey(
                        to="learner_api.placementcoach", db_column="coach_id", db_index=False,
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    ),
                ),
                migrations.AddField(
                    "importedmeetingownership",
                    "coach",
                    models.ForeignKey(
                        to="learner_api.placementcoach", db_column="coach_id", db_index=False,
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    ),
                ),
                migrations.AddField(
                    "importedreviewinstance",
                    "coach",
                    models.ForeignKey(
                        to="learner_api.placementcoach", db_column="coach_id", db_index=False,
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    ),
                ),
                migrations.AddField(
                    "migratedreviewsignature",
                    "signer_account_link",
                    models.ForeignKey(
                        to="login.loginaccount", db_column="signer_account_link_id", db_index=False,
                        null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                        related_name="+",
                    ),
                ),
                migrations.AddField(
                    "reviewbookingreschedule",
                    "coach",
                    models.ForeignKey(
                        to="learner_api.placementcoach", db_column="coach_id", db_index=False,
                        on_delete=django.db.models.deletion.PROTECT, related_name="+",
                    ),
                ),
                migrations.AddIndex(
                    "coachcalendarcolorpreference",
                    models.Index(fields=["coach", "scope"], name="coach_color_owner_scope_idx"),
                ),
                migrations.AddIndex(
                    "coachmanualattendance",
                    models.Index(
                        fields=["coach", "learner_profile_id", "-session_date"],
                        name="coach_manual_att_owner_idx",
                    ),
                ),
                migrations.AddConstraint(
                    "coachcalendarcolorpreference",
                    models.UniqueConstraint(
                        fields=["coach", "scope", "scope_key"],
                        name="coach_color_pref_owner_scope_key_uniq",
                    ),
                ),
                migrations.AddConstraint(
                    "importedreviewinstance",
                    models.UniqueConstraint(
                        fields=["coach", "event_key"],
                        name="coach_imported_review_owner_event_unique",
                    ),
                ),
                migrations.DeleteModel("CoachingCompletionReminder"),
                migrations.DeleteModel("CoachingCompletionDigest"),
                migrations.DeleteModel("CoachingCompletionSession"),
            ],
        ),
    ]
