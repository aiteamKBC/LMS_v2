"""Close Live authoring and booking without moving the curriculum's weeks."""
from curriculum_api.catalogue.domain.closed_weeks import _day, with_closed_weeks  # noqa: F401 - old public path


def closed_date_reason(plan, value):
    day = _day(value)
    if day:
        for week in plan.get('closedWeeks') or []:
            if _day(week['startDate']) <= day <= _day(week['endDate']):
                labels = ', '.join(str(item.get('label') or item.get('title') or 'Holiday')
                                   for item in week.get('holidays') or [])
                return f'No live sessions in this holiday week ({labels}). Reading and quizzes remain available.'
    return ''


def module_closure_plan(module, weeks=None):
    """Use the same effective group pattern and selected country holidays."""
    if not module.get('start_date'):
        return {'sessions': [], 'closedWeeks': []}
    from curriculum_api.catalogue.infrastructure import calendar_runtime
    from curriculum_api.catalogue.domain import delivery_values
    from curriculum_api.catalogue.infrastructure import placement_runtime
    from curriculum_api.catalogue.infrastructure import session_plan_composition
    group = placement_runtime.fetch_group_row(module.get('group_id')) if module.get('group_id') else None
    delivery = calendar_runtime.module_delivery_row(module, group)
    count = max(len(weeks or []), delivery_values.module_stored_week_count(module))
    return session_plan_composition.module_session_plan_for_weeks(delivery, count)


def closed_week_ids(module, weeks, plan):
    numbers = {week['weekNumber'] for week in plan.get('closedWeeks') or []}
    if not numbers:
        return set()
    from curriculum_api.catalogue.domain import delivery_values
    from curriculum_api.catalogue.infrastructure import structure_runtime
    from curriculum_api import weekly_schedule
    from ...week_plan_alignment import week_plan_offset
    sessions = plan.get('sessions') or []
    if structure_runtime.module_structure_uses_session_rows(weeks, delivery_values.module_stored_session_count(module),
                                            delivery_values.delivery_days_per_week(module)):
        return {str(week.get('id') or '') for index, week in enumerate(weeks)
                if index < len(sessions) and sessions[index].get('weekNumber') in numbers}
    offset = 0 if weekly_schedule.module_week_boundary_mode(module) == 'calendar' else week_plan_offset(weeks, sessions)
    return {str(week.get('id') or '') for index, week in enumerate(weeks)
            if index + 1 - offset in numbers}


def without_new_closed_live(module, weeks, stored_components, *, request=None):
    """Never trust copied booking settings as proof of a historical component."""
    from curriculum_api.catalogue.domain import authoring_errors
    from curriculum_api.catalogue.domain import content_validation
    # New group-created week shells do not have database IDs yet. Distinguish
    # them by position so one closed shell cannot close every empty-ID shell.
    indexed = [{**week, 'id': week.get('id') or f'__holiday_week_{index}'}
               for index, week in enumerate(weeks)]
    plan = module_closure_plan(module, indexed)
    closed = closed_week_ids(module, indexed, plan)
    retained = {str(row.get('id')): str(row.get('week_id')) for row in stored_components
                if content_validation.frontend_component_type(row.get('type')) == 'live-session'
                and not row.get('deleted_at')}
    from curriculum_api.catalogue.domain.component_schedule import clean_str, parse_int, parse_json_value
    stored_by_id = {str(row.get('id')): row for row in stored_components
                    if str(row.get('id')) in retained}
    from curriculum_api.reading_week import authorise, validate_links
    approved = authorise(module, indexed, plan, closed, stored_by_id, request)
    content_moves = set()
    for week in weeks:
        for component in week.get('components') or []:
            identifier = str(component.get('id'))
            previous = stored_by_id.get(identifier)
            if not previous:
                continue
            settings = component.get('settings') or {}
            original = parse_json_value(previous.get('settings', previous.get('settings_json')), {})
            original = original if isinstance(original, dict) else {}
            source = clean_str(original.get('sessionScheduleWeekId')) or retained[identifier]
            # Existing content may be organised under a closed week without
            # scheduling a session there. Only the stored identity and unchanged
            # delivery date qualify; copied/new Live content remains prohibited.
            if (clean_str(settings.get('sessionScheduleWeekId')) == source
                    and parse_int(settings.get('sessionScheduleSlot'), 0) > 0
                    and (not original.get('sessionScheduleWeekId')
                         or settings.get('sessionScheduleSlot') == original.get('sessionScheduleSlot'))
                    and clean_str(settings.get('sessionDate')) == clean_str(original.get('sessionDate'))):
                content_moves.add(identifier)
    for index, week in enumerate(weeks):
        for component in week.get('components') or []:
            identifier = str(component.get('id'))
            if (content_validation.stored_component_type(component.get('type')) == 'live_session'
                    and identifier in retained and retained[identifier] != str(week.get('id'))
                    and identifier not in content_moves
                    and (str(indexed[index]['id']) in closed
                         or closed_date_reason(plan, (component.get('settings') or {}).get('sessionDate')))):
                raise authoring_errors.ModuleAuthoringValidationError([{'path': f'weekStructure[{index}].components',
                    'message': 'An existing Live session cannot be moved into a holiday week. Its original booking and recording must stay linked.'}])
    result = [{**week, 'components': [component for component in week.get('components') or []
             if content_validation.stored_component_type(component.get('type')) != 'live_session'
             or (str(indexed[index]['id']) not in closed
                 and not closed_date_reason(plan, (component.get('settings') or {}).get('sessionDate')))
             or retained.get(str(component.get('id'))) == str(week.get('id'))
             or str(component.get('id')) in approved
             or str(component.get('id')) in content_moves]}
            for index, week in enumerate(weeks)]
    validate_links(module, result, stored_components)
    if request is not None and any(len(before.get('components') or []) != len(after['components'])
                                   for before, after in zip(weeks, result)):
        from curriculum_api.reading_week import refuse
        refuse('A live session in a reading week needs confirmation. Reload the delivery plan and choose a teaching day.')
    return result
