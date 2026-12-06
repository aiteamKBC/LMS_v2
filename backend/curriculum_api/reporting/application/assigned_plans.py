"""Resolve reporting expectations through the learner module-membership rule."""


def assigned_plans_for_scope(plan, learners, *, read_facts, members_for_lineages, build_plans):
    learners = list(learners or [])
    if not learners:
        return {}
    modules = plan.get('moduleRows') or []
    lineages = {
        str(row['module_catalogue_id']): {
            'found': True,
            'programmeId': row.get('programme_id'),
            'cohortId': row.get('cohort_id'),
            'groupId': row.get('group_id'),
            'moduleCatalogueId': row['module_catalogue_id'],
            'learnerRosterMode': row.get('learner_roster_mode'),
        }
        for row in modules
    }
    facts = read_facts(set(lineages), [row['id'] for row in learners])
    facts_by_id = {str(row['id']): index for index, row in enumerate(facts)}
    if any(str(row['id']) not in facts_by_id for row in learners):
        from curriculum_api.progress_errors import LearnerProgressUnavailable
        raise LearnerProgressUnavailable('Learner module assignments could not be verified.')
    memberships = members_for_lineages(lineages, facts, {})
    module_ids_by_learner = {str(row['id']): [] for row in learners}
    for module_id, indexes in memberships.items():
        for index in indexes or ():
            key = str(facts[index]['id'])
            if key in module_ids_by_learner:
                module_ids_by_learner[key].append(module_id)
    return build_plans(plan, [
        {**learner, 'assignedModuleIds': module_ids_by_learner[str(learner['id'])]}
        for learner in learners
    ])
