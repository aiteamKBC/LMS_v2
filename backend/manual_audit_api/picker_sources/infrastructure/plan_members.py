"""Shared reads behind the pickers: a plan group's members, its learner, and Aptem programme coverage."""
from learner_api.aptem_identity import CURRENT_APTEM_IDENTITY_CTE


def _member_ids(cur, group_id):
    cur.execute(
        'select aptem_id from "Manual_audit".plan_group_members '
        'where group_id = %s and left_at is null',
        [group_id],
    )
    return [row[0] for row in cur.fetchall()]


def _plan_learner(cur, group_id):
    """The learner behind a learner-plan: (aptem_id, learner_id) or None."""
    cur.execute(
        '''
        select gm.aptem_id, l.learner_id
        from "Manual_audit".plan_group_members gm
        join "Manual_audit".learners l on l.aptem_id = gm.aptem_id
        where gm.group_id = %s and gm.left_at is null
        order by gm.joined_at
        limit 1
        ''',
        [group_id],
    )
    return cur.fetchone()


def _programme_variant_rows(cur):
    """Return normalized current programme placement coverage."""
    cur.execute(
        f'''with {CURRENT_APTEM_IDENTITY_CTE}
        select btrim(identity.programme_name) as programme,
               count(*) as aptem_learners,
               count(l.aptem_id) as in_cohort
        from current_aptem_identity identity
        left join "Manual_audit".learners l on l.aptem_id = identity.aptem_id
        where coalesce(btrim(identity.programme_name), '') <> ''
        group by 1
        '''
    )
    return cur.fetchall()
