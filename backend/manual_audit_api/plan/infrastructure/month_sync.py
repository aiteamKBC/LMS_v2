"""Seed and sync a group's months from its members' training plans.

Moved from manual_audit_api/plan_views.py unchanged.
"""
import datetime

from manual_audit_api.plan.domain.plan_inputs import _MONTH_RE, _month_label


# --- training-plan month sync ---------------------------------------------------
#
# One shared plan per group, but each learner keeps THEIR OWN calendar dates:
# the group months hold the majority training-plan window, and every member
# whose Aptem training plan differs gets per-member month rows
# (plan_member_months) that the projection prefers over the group months.

def _training_plan_months(cur, aptem_ids):
    """aptem_id -> ['YYYY-MM', ...] from Audit.learner_match.aptem_training_plan."""
    if not aptem_ids:
        return {}
    cur.execute(
        '''
        select lm.aptem_id, tp.ord, tp.item ->> 'date'
        from "Audit".learner_match lm,
             lateral jsonb_array_elements(lm.aptem_training_plan::jsonb)
                 with ordinality as tp(item, ord)
        where lm.aptem_id = any(%s)
          and lm.aptem_training_plan is not null
          and jsonb_typeof(lm.aptem_training_plan::jsonb) = 'array'
        order by lm.aptem_id, tp.ord
        ''',
        [list(set(aptem_ids))],
    )
    plans = {}
    for aptem_id, _ord, date_text in cur.fetchall():
        month = str(date_text or "")[:7]
        if _MONTH_RE.match(month):
            plans.setdefault(aptem_id, []).append(month)
    return plans


def _seed_group_months_from_plans(cur, group_id, plans):
    """Group months = the most common training-plan month list among members."""
    if not plans:
        return []
    counted = {}
    for months in plans.values():
        counted[tuple(months)] = counted.get(tuple(months), 0) + 1
    majority = list(max(counted, key=counted.get))
    for index, month in enumerate(majority, start=1):
        cur.execute(
            '''
            insert into "Manual_audit".plan_months
                (group_id, month_index, calendar_month, label, anchor_date)
            values (%s, %s, %s, %s, %s)
            on conflict (group_id, month_index) do nothing
            ''',
            [group_id, index, month, _month_label(month), datetime.date.fromisoformat(f"{month}-01")],
        )
    return majority


def _sync_member_months(cur, group_id, aptem_ids):
    """Store each member's OWN training-plan months where they differ from the
    group's months — the projection buckets that learner's rows under their
    own calendar dates."""
    cur.execute(
        'select month_index, calendar_month from "Manual_audit".plan_months '
        'where group_id = %s order by month_index',
        [group_id],
    )
    group_months = [row[1] for row in cur.fetchall()]
    if not group_months:
        return 0
    plans = _training_plan_months(cur, aptem_ids)
    synced = 0
    for aptem_id, months in plans.items():
        if months == group_months:
            # Identical to the group -> no override rows needed.
            cur.execute(
                'delete from "Manual_audit".plan_member_months where group_id = %s and aptem_id = %s',
                [group_id, aptem_id],
            )
            continue
        cur.execute(
            'delete from "Manual_audit".plan_member_months where group_id = %s and aptem_id = %s',
            [group_id, aptem_id],
        )
        # Map by index: the learner's Nth plan month replaces group month N.
        # A learner with a shorter plan simply follows the group for the tail.
        for index, month in enumerate(months[: max(len(group_months), len(months))], start=1):
            cur.execute(
                '''
                insert into "Manual_audit".plan_member_months
                    (group_id, aptem_id, month_index, calendar_month, anchor_date)
                values (%s, %s, %s, %s, %s)
                on conflict (group_id, aptem_id, month_index) do update set
                    calendar_month = excluded.calendar_month,
                    anchor_date = excluded.anchor_date
                ''',
                [group_id, aptem_id, index, month, datetime.date.fromisoformat(f"{month}-01")],
            )
        synced += 1
    return synced


def _seed_months_from_learner_plan(cur, group_id, aptem_id):
    """Seed plan months straight from THIS learner's Aptem training plan —
    labels exactly as Aptem shows them, dates untouched."""
    cur.execute(
        '''
        select lm.aptem_training_plan from "Audit".learner_match lm
        where lm.aptem_id = %s and lm.aptem_training_plan is not null
        ''',
        [aptem_id],
    )
    row = cur.fetchone()
    if not row:
        return 0
    from manual_audit_api.match_ledger.domain.value_parsing import _training_plan_from_audit

    plan = _training_plan_from_audit(row[0])
    index = 0
    for month in plan["months"]:
        date_text = str(month.get("date") or "")[:10]
        calendar_month = date_text[:7]
        if not _MONTH_RE.match(calendar_month):
            continue
        index += 1
        label = str(month.get("month") or "").strip() or _month_label(calendar_month)
        cur.execute(
            '''
            insert into "Manual_audit".plan_months
                (group_id, month_index, calendar_month, label, anchor_date)
            values (%s, %s, %s, %s, %s)
            on conflict (group_id, month_index) do nothing
            ''',
            [group_id, index, calendar_month, label[:200], datetime.date.fromisoformat(date_text)],
        )
    return index
