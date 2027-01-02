"""One presentation for Studio; the full Tab View contract is unchanged."""
from old_otjh.service import ServiceError
from .learner_detail import build_learner_detail, weekly_read_scope, request_read_scope
from .studio_read_context import studio_read_scope


def plan_projection_sql(column):
    if column not in ('Training_plan', 'Learning_plan'):
        raise ValueError('Unknown assignment column')
    # Keep every module attribute (including programme/KSB identity and explicit
    # assignment mode), week scheduling metadata, array order, nulls and legacy
    # id-less entries. Only superseded component-content snapshots are omitted;
    # read always resolves the exact assigned presentation from current master.
    return f'''CASE WHEN jsonb_typeof("{column}"::jsonb)='array' THEN
      (SELECT coalesce(jsonb_agg(CASE WHEN jsonb_typeof(item)='object'
          AND nullif(btrim(item->>'moduleId'),'') IS NOT NULL
          THEN CASE WHEN jsonb_typeof(item->'weeks')='array' THEN
            jsonb_set(item-'components', '{{weeks}}',
              (SELECT coalesce(jsonb_agg(CASE WHEN jsonb_typeof(week_item)='object'
                THEN week_item-'components' ELSE week_item END ORDER BY week_ordinal), '[]'::jsonb)
               FROM jsonb_array_elements(item->'weeks') WITH ORDINALITY weeks(week_item,week_ordinal)))
            ELSE item-'components' END ELSE item END ORDER BY ordinal), '[]'::jsonb)
       FROM jsonb_array_elements("{column}"::jsonb) WITH ORDINALITY entries(item,ordinal))
      ELSE "{column}"::jsonb END'''


def load_studio_source(model, pk):
    from django.db.models import JSONField
    from django.db.models.expressions import RawSQL
    query = model.all_learners.defer('training_plan', 'learning_plan')
    for field, column in (('training_plan', 'Training_plan'), ('learning_plan', 'Learning_plan')):
        query = query.annotate(**{f'_studio_{field}': RawSQL(plan_projection_sql(column), [], output_field=JSONField())})
    source = query.get(pk=pk)
    source.training_plan = source._studio_training_plan
    source.learning_plan = source._studio_learning_plan
    return source


@studio_read_scope()
@weekly_read_scope()
@request_read_scope()
def read_studio_activity(source, pk, component_id):
    from .studio_eligibility import require_studio_module
    from . import canonical_learning
    module_id = require_studio_module(source.learner_type, pk, source=source)
    # Curriculum identity only narrows the subsequent authoritative assignment
    # resolver. It never grants membership by itself.
    matches = canonical_learning.query('''SELECT id FROM curriculum.components
        WHERE id=%s AND module_catalogue_id=%s AND type='powerpoint' ''', [component_id, module_id])
    if len(matches) != 1:
        raise ServiceError('This presentation is unavailable.', 'not_found', 404)
    detail = build_learner_detail(source, pk, compact=True, read_only=True,
        activity_component_id=component_id, studio_presentation_module=module_id)
    components = [c for c in detail['components'] if c.get('componentId') == component_id
                  and c.get('moduleId') == module_id and c.get('type') == 'powerpoint']
    if len(components) != 1:
        raise ServiceError('This assigned presentation is unavailable.', 'not_found', 404)
    component = components[0]
    detail['components'] = components
    detail['modules'] = [component['module']]
    detail['week'] = [w for w in detail['week'] if w.get('moduleId') == module_id and w.get('weekId') == component.get('weekId')]
    for key in ('quizAttempts', 'videoProgress', 'componentProgress', 'retiredQuizComponents'):
        detail[key] = [r for r in detail.get(key, []) if r.get('componentId') == component_id]
    detail['componentMarkingStatus'] = {k:v for k,v in detail.get('componentMarkingStatus', {}).items() if k == component_id}
    detail.pop('activityFeed', None)
    return detail
