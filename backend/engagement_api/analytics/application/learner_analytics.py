"""Build the learner analytics rows batch by batch.

Moved from engagement_api/views.py unchanged.
"""
from django.conf import settings
from django.db.models import Count, Sum
from django.utils import timezone as dj_timezone
from engagement_api.analytics.domain.learner_signals import _last_active, _quiz_average, _risk_level
from engagement_api.models import AttendanceIntervention, ClubMembership, PointsGrant
from engagement_api.services import compute_engagement_score


def learner_analytics_batch_size():
    try:
        return max(1, int(getattr(settings, 'LEARNER_ANALYTICS_BATCH_SIZE', 200)))
    except (TypeError, ValueError):
        return 200


def build_learner_analytics(programme=None, cohort=None, batch_size=None):
    """The learner-analytics rows, built in batches of learners (C8).

    The whole roster's ids are read first (cheap), so the bulk sidecar queries
    still run once for everyone. The profiles themselves, with their progress
    history, plan and KSBs, are then loaded and serialised one batch at a
    time, so memory follows one batch instead of the whole roster. The rows
    and their order are the same as the single-pass version.
    """
    from coach_api.caseload.infrastructure.profiles import all_learner_profile_keys, iter_learner_profile_batches
    from coach_api.caseload.application.serializers import serialize_caseload_learner
    from learner_api.attendance import _summarize_attendance
    from learner_api.teams_attendance import fetch_verified_teams_attendance_rows

    keys = all_learner_profile_keys(programme=programme, cohort=cohort)
    if not keys:
        return []

    profile_ids = [profile_id for profile_id, _ in keys]
    learner_ids = [str(enrolment_id) for _, enrolment_id in keys]

    # -- Bulk sidecars: one query each, never one per learner -----------------
    attendance_rows = fetch_verified_teams_attendance_rows(profile_ids)
    attendance_by_profile_id = {}
    for row in attendance_rows:
        attendance_by_profile_id.setdefault(row['learner_id'], []).append(row)
    attendance_by_profile_id = {
        pid: _summarize_attendance(rows) for pid, rows in attendance_by_profile_id.items()
    }

    month_start = dj_timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    points_all_time = dict(
        PointsGrant.objects.filter(enrolment_id__in=learner_ids)
        .values('enrolment_id').annotate(total=Sum('points')).values_list('enrolment_id', 'total')
    )
    points_this_month = dict(
        PointsGrant.objects.filter(enrolment_id__in=learner_ids, awarded_at__gte=month_start)
        .values('enrolment_id').annotate(total=Sum('points')).values_list('enrolment_id', 'total')
    )
    club_counts = dict(
        ClubMembership.objects.filter(enrolment_id__in=learner_ids, status='active')
        .values('enrolment_id').annotate(total=Count('club_id')).values_list('enrolment_id', 'total')
    )
    open_interventions = {}
    for intervention in (
        AttendanceIntervention.objects.filter(enrolment_id__in=learner_ids, resolved=False).order_by('-created_at')
    ):
        open_interventions.setdefault(intervention.enrolment_id, intervention)  # most recent wins
    learners = []
    for profiles in iter_learner_profile_batches(profile_ids, batch_size or learner_analytics_batch_size()):
        for row in profiles:
            engagement_id = str(row.enrolment_id)
            base = serialize_caseload_learner(row, refresh_live_snapshots=False)
            progress_entries = row.training_plan_progress or []
            attendance = attendance_by_profile_id.get(row.id)

            otjh_completed = base['otjhCompleted'] or 0
            otjh_target = base['otjhTarget'] or 1
            otjh_progress = min(100, round(otjh_completed / otjh_target * 100)) if otjh_target else None
            ksb_progress = base['ksbProgress'] if base['ksbProgressAvailable'] else None
            attendance_rate = attendance['attendanceRate'] if attendance else None
            quiz_average = _quiz_average(progress_entries)

            score = compute_engagement_score(attendance_rate, ksb_progress, otjh_progress, quiz_average)
            intervention = open_interventions.get(engagement_id)

            learners.append({
                'id': engagement_id,
                'name': base['name'],
                'programme': row.programme or '',
                'cohort': base['cohortName'],
                'coach': base['coachName'],
                'engagementScore': score,
                'riskLevel': _risk_level(score),
                'overallStatus': base['status'],
                'flags': base['riskFlags'],
                'attendanceRate': attendance_rate,
                'sessionsAttended': attendance['present'] if attendance else None,
                'totalSessions': attendance['sessions'] if attendance else None,
                'sessionsMissed': attendance['absent'] if attendance else None,
                'consecutiveMissed': attendance['consecutiveMissed'] if attendance else None,
                'lastAttendance': attendance['lastSessionDate'] if attendance else None,
                'otjhHours': otjh_completed,
                'otjhTarget': otjh_target,
                'ksbProgress': ksb_progress,
                'evidenceSubmitted': base['evidenceCompletedCount'],
                'evidenceTarget': base['evidenceCount'],
                'quizAverage': quiz_average,
                # The retired chat subsystem does not supply this optional metric.
                'messageResponse': None,
                'clubActivity': club_counts.get(engagement_id, 0),
                'lastActive': _last_active(progress_entries, attendance),
                'points': points_all_time.get(engagement_id, 0),
                'pointsThisMonth': points_this_month.get(engagement_id, 0),
                'attendanceAction': intervention.action if intervention else None,
                'employerNotified': intervention.employer_notified if intervention else False,
                'interventionDate': intervention.intervention_date.isoformat() if intervention and intervention.intervention_date else None,
            })
        del profiles  # free this batch's prefetched history before the next one
    return learners
