"""Scoped Development data correction. Defaults to a rolled-back rehearsal.

Keep the original catalogue, quiz ownership and source results for history.
Only existing assignees receive the new course. No Django startup or providers.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.verify_inclusion_canonical_targets import connect_development

MODULE = 'MOD-20260822DDAA061F0BB8'
COURSE = 'FREECOURSE-MOVE-' + MODULE
SOURCE = 878


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def move(conn):
    require(conn.execute("SELECT current_database(),current_setting('neon.branch_id',true)").fetchone()
            == ('neondb', 'br-raspy-sky-abvs8lq9'), 'Wrong Development database')
    conn.execute("SET LOCAL lock_timeout='5s'")
    conn.execute("SET LOCAL statement_timeout='30s'")
    # Protect the inspected no-progress prerequisite for the whole transaction.
    conn.execute('''LOCK TABLE "Learner".source_lms_activity_results,
        "Learner".subject_activity_attempts,"Learner".learner_progress_entries,
        "Learner".learner_training_plan_modules,"Learner".learner_source_course_memberships
        IN SHARE ROW EXCLUSIVE MODE''')
    module = conn.execute('SELECT title,status FROM curriculum.modules WHERE module_catalogue_id=%s FOR UPDATE', [MODULE]).fetchone()
    require(module == ('Market Research  Executive Level 4-KSBs', 'active'), 'Source changed or already moved')
    require(not conn.execute('SELECT 1 FROM curriculum.free_courses WHERE id=%s', [COURSE]).fetchone(), 'Destination exists')
    require(conn.execute('SELECT source_system,source_course_ref FROM curriculum.source_courses WHERE id=%s AND curriculum_module_ref=%s',
                         [SOURCE, MODULE]).fetchone() == ('old_lms', '107101'), 'Source lineage changed')
    weeks = conn.execute('SELECT id FROM curriculum.weeks WHERE module_catalogue_id=%s FOR UPDATE', [MODULE]).fetchall()
    components = conn.execute('SELECT id FROM curriculum.components WHERE module_catalogue_id=%s FOR UPDATE', [MODULE]).fetchall()
    require((len(weeks), len(components)) == (4, 87), 'Content inventory changed')
    require(not conn.execute('SELECT 1 FROM curriculum.live_sessions WHERE module_catalogue_id=%s', [MODULE]).fetchone(), 'Meeting dependencies require review')
    require(not conn.execute('''SELECT 1 FROM "Learner".learner_progress_entries WHERE curriculum_component_fk IN
        (SELECT id FROM curriculum.components WHERE module_catalogue_id=%s)''', [MODULE]).fetchone(), 'Progress requires preservation review')
    require(not conn.execute('''SELECT 1 FROM "Learner".subject_activity_attempts WHERE source_activity_fk IN
        (SELECT id FROM curriculum.source_activities WHERE source_course_id=%s)''', [SOURCE]).fetchone(), 'Attempts require preservation review')
    result_sql = '''SELECT to_jsonb(r)::text FROM "Learner".source_lms_activity_results r
        JOIN "Learner".learner_source_course_memberships m ON m.id=r.membership_id
        WHERE m.source_course_id=%s ORDER BY to_jsonb(r)::text'''
    results_before = conn.execute(result_sql, [SOURCE]).fetchall()
    require(len(results_before) == 120, 'Historical result inventory changed')
    require(not conn.execute('''SELECT 1 FROM "Learner".source_lms_activity_results r
        JOIN "Learner".learner_source_course_memberships m ON m.id=r.membership_id
        WHERE m.source_course_id=%s AND (r.status IS DISTINCT FROM 'not_started'
        OR r.video_started OR r.video_completed OR r.reading_viewed OR r.quiz_attempted OR r.quiz_passed)''', [SOURCE]).fetchone(),
        'Started learning requires progress migration review')
    conn.execute('''CREATE TEMP TABLE ksb_move_owners ON COMMIT DROP AS
        SELECT learner_id FROM "Learner".learner_training_plan_modules
        WHERE curriculum_module_id=%s AND retired_at IS NULL
        UNION SELECT learner_id FROM "Learner".learner_source_course_memberships
        WHERE source_course_id=%s AND deleted_at IS NULL''', [MODULE, SOURCE])
    require(conn.execute('SELECT count(*) FROM ksb_move_owners').fetchone()[0] == 2, 'Assignment scope changed')
    conn.execute('''INSERT INTO curriculum.free_courses
        (id,course_name,description,display_order,component_count,week_count,cover_image_url,course_type,is_for_sale,price,currency,status)
        SELECT %s,title,description,(SELECT coalesce(max(display_order),-1)+1 FROM curriculum.free_courses),
        87,4,cover_image_url,'free',is_for_sale,price,currency,'active'
        FROM curriculum.modules WHERE module_catalogue_id=%s''', [COURSE, MODULE])
    conn.execute('''INSERT INTO curriculum.free_course_weeks
        (id,course_id,display_order,component_count,total_otjh,week_number,title,summary,
         learning_outcomes,status,holiday_note_enabled,holiday_note,legacy_copied_from_week_id)
        SELECT 'FREEWEEK-MOVE-'||w.id,%s,w.display_order,
        (SELECT count(*) FROM curriculum.components c WHERE c.week_id=w.id),
        (SELECT coalesce(sum(expected_otjh),0) FROM curriculum.components c WHERE c.week_id=w.id),
        w.week_number,w.title,w.summary,w.learning_outcomes,w.status,w.holiday_note_enabled,w.holiday_note,w.id
        FROM curriculum.weeks w WHERE w.module_catalogue_id=%s''', [COURSE, MODULE])
    conn.execute('''INSERT INTO curriculum.free_programme_components
        (id,free_module_id,programme_id,type,title,description,expected_otjh,points,
         reflection_required,workplace_evidence_required,tutor_validation_required,display_order,settings_json)
        SELECT 'FREECOMP-MOVE-'||id,'FREEWEEK-MOVE-'||week_id,'FREE-COURSES',type,title,description,
        expected_otjh,points,reflection_required,workplace_evidence_required,tutor_validation_required,display_order,
        coalesce(settings_json,'{}'::jsonb)||jsonb_build_object('lmsMigrationLineage',jsonb_build_object(
          'kind','module_to_free_course','moduleCatalogueId',module_catalogue_id,'weekId',week_id,'componentId',id))
        FROM curriculum.components WHERE module_catalogue_id=%s''', [MODULE])
    # The insert trigger queues media imports. These exact new rows reuse existing
    # media; remove only this transaction's destination jobs before worker visibility.
    conn.execute('DELETE FROM public.curriculum_video_change WHERE target_kind=%s AND target_id=%s', ['free_course', COURSE])
    conn.execute('''INSERT INTO "Learner".learner_free_courses(learner_id,position,free_course_ref)
        SELECT o.learner_id,(SELECT coalesce(max(position),-1)+1 FROM "Learner".learner_free_courses f
        WHERE f.learner_id=o.learner_id),%s FROM ksb_move_owners o''', [COURSE])
    conn.execute('''UPDATE "Learner".learner_training_plan_modules SET retired_at=now()
        WHERE curriculum_module_id=%s AND retired_at IS NULL''', [MODULE])
    conn.execute('''UPDATE "Learner".learner_source_course_memberships SET deleted_at=now()
        WHERE source_course_id=%s AND deleted_at IS NULL''', [SOURCE])
    conn.execute("UPDATE curriculum.modules SET status='inactive',updated_at=now() WHERE module_catalogue_id=%s", [MODULE])
    require(conn.execute(result_sql, [SOURCE]).fetchall() == results_before, 'Historical results changed')
    require(conn.execute('''SELECT count(*) FROM curriculum.components c
        JOIN curriculum.free_programme_components f ON f.id='FREECOMP-MOVE-'||c.id
        WHERE c.module_catalogue_id=%s AND f.type=c.type AND f.title=c.title
        AND f.description IS NOT DISTINCT FROM c.description
        AND (f.settings_json-'lmsMigrationLineage')=coalesce(c.settings_json,'{}'::jsonb)
        AND f.expected_otjh=c.expected_otjh''', [MODULE]).fetchone()[0] == 87, 'Content parity failed')
    # The secured Free Course quiz reader supports unchanged legacy normal owners.
    require(conn.execute('''SELECT count(*) FROM curriculum.free_programme_components f
        JOIN curriculum.free_course_weeks w ON w.id=f.free_module_id
        JOIN curriculum.quizzes q ON q.id::text=f.settings_json->>'linkedQuizId'
        WHERE w.course_id=%s AND f.type='quiz' AND q.status='published'
        AND q.week_id IS NOT NULL AND q.free_course_week_id IS NULL
        AND NOT EXISTS (SELECT 1 FROM curriculum.quiz_course_links l WHERE l.quiz_id=q.id
            AND (l.free_course_id IS NOT NULL OR l.free_course_week_id IS NOT NULL))''', [COURSE]).fetchone()[0] == 27,
        'Quiz access parity failed')
    require(conn.execute('SELECT count(*) FROM "Learner".learner_free_courses WHERE free_course_ref=%s', [COURSE]).fetchone()[0] == 2,
            'Assignment parity failed')
    conn.execute('SET CONSTRAINTS ALL IMMEDIATE')
    return {'weeks': 4, 'activities': 87, 'quizzes': 27, 'assigned_learners': 2, 'historical_results_preserved': 120}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    connection = connect_development()
    try:
        connection.rollback()
        connection.read_only = False
        report = move(connection)
        if args.apply:
            connection.commit()
        else:
            connection.rollback()
        print(json.dumps({'committed': args.apply, **report}))
    except BaseException:
        connection.rollback()
        raise
    finally:
        connection.close()
