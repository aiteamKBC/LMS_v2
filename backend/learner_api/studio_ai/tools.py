"""Request-bound read-only tools; authorization is checked on every invocation."""
from .context import authorize
from .navigation import destination
from .retrieval import Retriever
from .routing import REGISTRY, MAX_CONTENT_QUERY_CHARS


def compact_context(context):
    """No content bodies/private scope; compact authoritative metadata once per turn."""
    if context.get('_teachingOnly'):
        return {**{k:context[k] for k in ('moduleTitle','weekTitle')},
            'weekNumber': context.get('teachingWeekNumber', context['weekNumber']),
            'deliverySlotNumber': context['weekNumber']}
    active = next((a for a in context['activities'] if a['id'] == context.get('activeActivityId')), None)
    visible = [a for a in context['activities'] if a['id'] == active['id'] or a['id'] in active.get('readingComponentIds', [])] if active else context['activities'][:12]
    points = [p for p in context['learningPoints'] if active['id'] in p['componentIds']] if active else context['learningPoints'][:20]
    return {**{k: context[k] for k in ('moduleId', 'moduleTitle', 'weekId', 'weekTitle', 'weekNumber', 'activeActivityId')},
        'weekNumber': context.get('teachingWeekNumber', context['weekNumber']),
        'deliverySlotNumber': context['weekNumber'],
        'activityCount': len(context['activities']), 'catalogLimited': len(visible) < len(context['activities']),
        'pointCount': len(context['learningPoints']), 'pointsLimited': len(points) < len(context['learningPoints']),
        'activities': [{k: a[k] for k in ('id', 'title', 'type', 'status', 'available', 'required',
            'pointNumber', 'tutorConversation', 'readingComponentIds') if a.get(k) is not None and a.get(k) != []}
            for a in visible],
        'learningPoints': [{k: p.get(k) for k in ('id', 'title', 'number')} for p in points]}


def schema(name, description, properties=None):
    properties = properties or {}
    return dict(type='function', function=dict(name=name, description=description,
        strict=True, parameters=dict(type='object', properties=properties,
            required=list(properties), additionalProperties=False)))


TOOLS = [
    schema('get_studio_capability', 'Read verified Studio interface purpose, location, steps and availability. Platform availability is separate from assigned resource availability; never substitute an unrelated activity.',
        {'capability_id': {'type': 'string', 'enum': [feature['id'] for feature in REGISTRY]}}),
    schema('get_current_week_context', 'Read the selected week, not the scheduled current week.'),
    schema('get_learning_points', 'Read assigned Learning Points and their member activities.'),
    schema('find_assigned_activity', 'Find assigned activities by title, type or canonical role.',
        {'query': {'type': 'string'}}),
    schema('get_activity_details', 'Read safe metadata and completion for an assigned activity.',
        {'activity_id': {'type': 'string'}}),
    schema('get_navigation_destination', 'Offer a validated click action for an assigned activity or Learning Point.',
        {'target_type': {'type': 'string', 'enum': ['activity', 'point']}, 'target_id': {'type': 'string'}}),
    schema('search_week_content', 'Retrieve source excerpts for educational explanations. Use assigned point_id/component_id to narrow; empty strings mean selected week. Never search other weeks.',
        {'query': {'type': 'string'}, 'point_id': {'type': 'string'}, 'component_id': {'type': 'string'}}),
]


class AuthorizedTools:
    def __init__(self, account, kind, pk, context):
        self.account, self.kind, self.pk, self.context = account, kind, pk, context
        self.actions = []
        self.calls = 0
        from .knowledge.integration import make_retriever
        self.retriever = make_retriever(self, Retriever)
        self.prepared_evidence = None

    def execute(self, name, args):
        authorize(self.account, self.kind, self.pk)
        self.calls += 1
        spec = next((t['function'] for t in TOOLS if t['function']['name'] == name), None)
        if (self.calls > 12 or not spec or not isinstance(args, dict)
                or set(args) != set(spec['parameters']['properties'])
                or any(not isinstance(v, str) or len(v) > (
                    MAX_CONTENT_QUERY_CHARS if name == 'search_week_content' and key == 'query' else 240)
                    for key, v in args.items())):
            return {'error': 'Tool request is unavailable.'}
        if name == 'get_current_week_context':
            return compact_context(self.context)
        if name == 'get_studio_capability':
            feature = next((f for f in REGISTRY if f['id'] == args['capability_id']), None)
            return ({key: feature[key] for key in ('id', 'title', 'purpose', 'location', 'steps', 'availability')}
                if feature else {'error': 'Unknown Studio capability.'})
        if name == 'search_week_content':
            import os
            from django.conf import settings
            if not getattr(settings, 'STUDIO_AI_CONTENT_PROVIDER_ENABLED', os.environ.get('STUDIO_AI_CONTENT_PROVIDER_ENABLED') == '1'):
                return {'sources': [], 'retrieval': {'attempted': False, 'status': 'disabled'},
                    'limitations': ['Content grounding is awaiting owner approval for external provider use. Do not claim to have searched or read course materials.']}
            result = self.retriever.search(args['query'], args['point_id'], args['component_id'])
            # Keep full navigation/citation identities server-side. Send shared
            # scope once, rather than repeating its action payload per excerpt.
            return {**result, 'moduleId': self.context['moduleId'], 'weekId': self.context['weekId'],
                'sources': [{k: source[k] for k in ('id', 'title', 'pointId', 'pointTitle', 'pointNumber',
                    'reference', 'componentId', 'excerpt', 'contextComplete') if k in source} for source in result['sources']]}
        if name == 'get_learning_points':
            return self.context['learningPoints']
        if name == 'find_assigned_activity':
            terms = args['query'].casefold().split()
            return [a for a in self.context['activities'] if all(term in ' '.join(str(a.get(k) or '')
                for k in ('title', 'type', 'weeklyRole', 'sourceContentType', 'navigationAliases')).casefold() for term in terms)]
        if name == 'get_activity_details':
            return next((a for a in self.context['activities'] if a['id'] == args['activity_id']),
                {'error': 'Assigned activity not found.'})
        action = destination(self.context, args['target_type'], args['target_id'])
        if action and action not in self.actions and len(self.actions) < 4:
            self.actions.append(action)
        return action or {'error': 'No authorized destination is available.'}
