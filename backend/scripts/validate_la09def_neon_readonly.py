"""Read-only LA-09D/E/F evidence against the named Development branch.

The script performs catalog/SELECT inspection only. It deliberately opens a
read-only repeatable-read transaction through the established Development
identity verifier and rolls the transaction back before exit.
"""
from __future__ import annotations

import json

from psycopg.rows import dict_row

from verify_inclusion_canonical_targets import connect_development


EXPECTED_PROJECT = "green-term-97168878"
EXPECTED_BRANCH = "br-raspy-sky-abvs8lq9"


def emit(name, value):
    print(json.dumps({name: value}, default=str, sort_keys=True))


def main() -> int:
    with connect_development() as connection:
        connection.row_factory = dict_row
        identity = connection.execute(
            "SELECT current_database() database,current_setting('neon.project_id') project_id,"
            "current_setting('neon.branch_id') branch_id,current_setting('transaction_read_only') read_only"
        ).fetchone()
        if identity != {
            "database": "neondb",
            "project_id": EXPECTED_PROJECT,
            "branch_id": EXPECTED_BRANCH,
            "read_only": "on",
        }:
            raise RuntimeError("Development identity/read-only verification failed")
        emit("identity", identity)

        monthly = connection.execute(r'''
          WITH candidates AS (
            SELECT p.id,p.learner_id,p.monthly_target_id,p.reporting_month,p.actual_seconds,p.deleted_at,
                   p.claimed_seconds,p.verified_seconds,p.submitted_at,p.declared_completed_at,
                   p.source_system,p.actual_basis,p.source_payload,p.ssot_updated_at,
                   t.report_month target_month,t.month_status,t.actual_seconds_total,
                   array_remove(array_agg(DISTINCT s.reporting_month),NULL) segment_months,
                   EXISTS(SELECT 1 FROM "Learner".learner_monthly_signatures sig
                     WHERE sig.monthly_target_id=t.id AND sig.review_confirmed IS TRUE) signed
            FROM "Learner".learner_progress_entries p
            JOIN "Learner".learner_monthly_targets t ON t.id=p.monthly_target_id
            LEFT JOIN "Learner".learner_activity_reporting_segments s ON s.progress_id=p.id
            WHERE coalesce(p.actual_seconds,0)>0
              AND p.reporting_month IS DISTINCT FROM t.report_month
            GROUP BY p.id,t.id
          ), classified AS (
            SELECT *,CASE
              WHEN cardinality(segment_months)=1 AND target_month=segment_months[1]
                THEN 'intentional_historical_allocation'
              WHEN submitted_at IS NOT NULL
                AND to_char(submitted_at AT TIME ZONE 'Europe/London','YYYY-MM')>='2026-10'
                AND coalesce(reporting_month,'')<'2026-10'
                AND target_month=to_char(coalesce(declared_completed_at,submitted_at)
                                          AT TIME ZONE 'Europe/London','YYYY-MM')
                THEN 'canonical_business_completion_month'
              WHEN target_month=source_payload->>'month'
                OR (target_month=source_payload->'hybrid_activity_recovery'->>'original_source_month'
                    AND coalesce((source_payload->'hybrid_activity_recovery'
                                  ->>'reporting_date_is_not_original_source_instant')::boolean,false))
                THEN 'approved_reporting_period_adjustment'
              ELSE 'confirmed_incorrect_or_unexplained'
            END classification
            FROM candidates
          )
          SELECT CASE WHEN deleted_at IS NULL THEN 'active' ELSE 'historical_deleted' END lifecycle,
                 classification,count(*) records,count(DISTINCT monthly_target_id) targets,
                 count(DISTINCT learner_id) learners,sum(actual_seconds) actual_seconds,
                 sum(coalesce(claimed_seconds,0)) claimed_seconds,
                 sum(coalesce(verified_seconds,0)) verified_seconds,
                 count(*) FILTER (WHERE signed) signed_records,
                 count(*) FILTER (WHERE month_status='finalized') finalized_records,
                 count(*) FILTER (WHERE month_status='locked') locked_records
          FROM classified GROUP BY lifecycle,classification ORDER BY lifecycle,classification
        ''').fetchall()
        emit("monthly_provenance", monthly)
        if any(row["classification"] == "confirmed_incorrect_or_unexplained" for row in monthly):
            raise RuntimeError("Unexplained monthly-target allocation remains")

        monthly_integrity = connection.execute(r'''
          WITH affected_targets AS (
            SELECT DISTINCT p.monthly_target_id id
            FROM "Learner".learner_progress_entries p
            JOIN "Learner".learner_monthly_targets t ON t.id=p.monthly_target_id
            WHERE p.deleted_at IS NULL AND coalesce(p.actual_seconds,0)>0
              AND p.reporting_month IS DISTINCT FROM t.report_month
          ), target_sums AS (
            SELECT t.id,t.learner_id,t.report_month,t.month_status,t.actual_seconds_total,
                   t.actual_updated_at,t.actual_summary
            FROM "Learner".learner_monthly_targets t
            JOIN affected_targets a ON a.id=t.id
          ) SELECT
            (SELECT count(*) FROM affected_targets) affected_targets,
            count(*) FILTER (WHERE actual_seconds_total IS DISTINCT FROM
              CASE WHEN actual_summary ? 'seconds' THEN (actual_summary->>'seconds')::bigint END)
              stale_actual_summaries,
            count(*) FILTER (WHERE actual_updated_at IS DISTINCT FROM
              CASE WHEN actual_summary ? 'computed_at'
                THEN (actual_summary->>'computed_at')::timestamptz END)
              stale_actual_timestamps,
            count(*) FILTER (WHERE month_status='finalized') finalized_targets,
            count(*) FILTER (WHERE month_status='locked') locked_targets,
            (SELECT count(*) FROM "Learner".learner_progress_entries p
              JOIN "Learner".learner_monthly_targets t ON t.id=p.monthly_target_id
              WHERE p.learner_id IS DISTINCT FROM t.learner_id) progress_owner_mismatches,
            (SELECT count(*) FROM curriculum.live_session_learner_attendance a
              JOIN "Learner".learner_monthly_targets t ON t.id=a.monthly_target_id
              WHERE a.learner_profile_id IS DISTINCT FROM t.learner_id) attendance_owner_mismatches,
            (SELECT count(*) FROM curriculum.live_session_learner_attendance a
              JOIN curriculum.live_session_occurrences o
                ON o.id=a.occurrence_id AND o.live_session_id=a.live_session_id
              JOIN "Learner".learner_monthly_targets t ON t.id=a.monthly_target_id
              WHERE to_char(o.scheduled_start AT TIME ZONE 'Europe/London','YYYY-MM')
                    IS DISTINCT FROM t.report_month) attendance_month_mismatches,
            (SELECT count(*) FROM "Learner".learner_monthly_signatures s
              JOIN "Learner".learner_monthly_targets t ON t.id=s.monthly_target_id
              WHERE s.learner_id IS DISTINCT FROM t.learner_id
                 OR s.report_month IS DISTINCT FROM t.report_month) signature_scope_mismatches
          FROM target_sums
        ''').fetchone()
        emit("monthly_integrity", monthly_integrity)
        if any(monthly_integrity[key] for key in (
            "stale_actual_summaries", "stale_actual_timestamps", "progress_owner_mismatches",
            "attendance_owner_mismatches", "attendance_month_mismatches", "signature_scope_mismatches",
        )):
            raise RuntimeError("Monthly ownership/summary integrity defect remains")

        quiz = connection.execute(r'''
          WITH dangling AS (
            SELECT ref.answer_ref,qa.id quiz_answer_id,qa.progress_id,qa.question_ref,
                   qa.result_snapshot
            FROM "Learner".learner_quiz_correct_answers ref
            JOIN "Learner".learner_quiz_answers qa ON qa.id=ref.quiz_answer_id
            LEFT JOIN curriculum.quiz_answers answer ON answer.id=ref.answer_ref
            WHERE answer.id IS NULL
          ), verified_sources AS (
            SELECT d.quiz_answer_id,
                   count(DISTINCT source.result_snapshot->>'correctText') verified_labels
            FROM dangling d
            JOIN "Learner".learner_quiz_correct_answers source_ref
              ON source_ref.answer_ref=d.answer_ref
            JOIN "Learner".learner_quiz_answers source
              ON source.id=source_ref.quiz_answer_id
             AND source.question_ref=d.question_ref
             AND source.result_snapshot ? 'correctText'
            GROUP BY d.quiz_answer_id
          ) SELECT count(*) dangling_correct_references,
                   count(DISTINCT progress_id) affected_progress,
                   count(*) FILTER (WHERE result_snapshot IS NULL) without_snapshot,
                   count(*) FILTER (WHERE result_snapshot ? 'correctText') saved_labels,
                   count(*) FILTER (WHERE result_snapshot IS NULL AND coalesce(verified_labels,0)=1)
                     recoverable_gaps,
                   count(*) FILTER (WHERE result_snapshot IS NULL AND coalesce(verified_labels,0)<>1)
                     unrecoverable_gaps
            FROM dangling LEFT JOIN verified_sources USING(quiz_answer_id)
        ''').fetchone()
        emit("quiz_history", quiz)
        recoverable = connection.execute(r'''
          SELECT target.id target_quiz_answer_id,target.progress_id target_progress_id,
                 source.id source_quiz_answer_id,source.progress_id source_progress_id,
                 target.question_ref,ref.answer_ref
          FROM "Learner".learner_quiz_answers target
          JOIN "Learner".learner_quiz_correct_answers ref ON ref.quiz_answer_id=target.id
          JOIN "Learner".learner_quiz_correct_answers source_ref ON source_ref.answer_ref=ref.answer_ref
          JOIN "Learner".learner_quiz_answers source ON source.id=source_ref.quiz_answer_id
            AND source.question_ref=target.question_ref AND source.result_snapshot ? 'correctText'
          LEFT JOIN curriculum.quiz_answers live ON live.id=ref.answer_ref
          WHERE live.id IS NULL AND target.result_snapshot IS NULL
          ORDER BY target.id,source.id
        ''').fetchall()
        emit("quiz_verified_recovery_sources", recoverable)

        coach = connection.execute(r'''
          SELECT count(*) total,
                 count(*) FILTER (WHERE status='ready' AND schema_version=23) valid_shape,
                 count(*) FILTER (WHERE expires_at<=clock_timestamp()) expired,
                 count(*) FILTER (WHERE expires_at>clock_timestamp()) current,
                 min(refreshed_at) oldest_refreshed,max(refreshed_at) newest_refreshed
          FROM platform_read_models WHERE model_key='coach.dashboard' AND scope_type='coach'
        ''').fetchone()
        outbox = connection.execute(r'''
          SELECT status,count(*) count FROM platform_read_model_outbox
          WHERE model_key='coach.dashboard' AND scope_type='coach'
          GROUP BY status ORDER BY status
        ''').fetchall()
        indexes = connection.execute(r'''
          SELECT tablename,indexname FROM pg_indexes
          WHERE schemaname='public' AND tablename IN ('platform_read_models','platform_read_model_outbox')
          ORDER BY tablename,indexname
        ''').fetchall()
        emit("coach_read_models", coach)
        emit("coach_outbox", outbox)
        emit("coach_indexes", indexes)
        connection.rollback()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
