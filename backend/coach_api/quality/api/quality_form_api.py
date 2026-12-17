"""Curriculum staff edit/publish the quality form; no calendar operations."""
import json
from uuid import UUID

from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from learner_api.constants import ACCESS_CURRICULUM
from login.permissions import require_access
from coach_api.quality.api.quality_review_api import guarded, _response
from coach_api.quality.domain.quality_form_definition import clean_definition, FIELD_TYPES, InvalidReview
from coach_api.quality.domain.quality_review_types import review_type
from coach_api.quality.infrastructure import quality_review_store as store


@require_http_methods(['GET','PUT'])
@require_access(ACCESS_CURRICULUM)
@csrf_protect
@guarded
def quality_form(request):
    kind=review_type(request.GET.get('reviewType',''))
    if request.method=='GET':
        return _response({'template':store.read_template(kind) if kind else store.read_template(),'fieldTypes':list(FIELD_TYPES)})
    if len(request.body)>250000:
        raise InvalidReview('The form definition is too large.')
    try: value=json.loads(request.body)
    except (ValueError,UnicodeDecodeError): raise InvalidReview('The form save request is invalid.')
    if not isinstance(value,dict) or set(value)!={'definition','expectedRevision','requestId','publish'}:
        raise InvalidReview('Send the definition, expected revision and save identifier.')
    if type(value['expectedRevision']) is not int or value['expectedRevision']<0 or type(value['publish']) is not bool:
        raise InvalidReview('The form revision or publication choice is invalid.')
    if not isinstance(value['requestId'],str):
        raise InvalidReview('Use a valid form save identifier.')
    request_id=str(UUID(value['requestId']))
    definition=clean_definition(value['definition'])
    if kind != definition.get('reviewType',''):
        raise InvalidReview('The form does not match the selected library card.')
    saved=store.save_template(definition,expected=value['expectedRevision'],request_id=request_id,
                              actor=request.quality_actor['id'],publish=value['publish'])
    return _response({'template':saved,'fieldTypes':list(FIELD_TYPES)})


@require_http_methods(['GET','POST'])
@require_access(ACCESS_CURRICULUM)
@csrf_protect
@guarded
def quality_forms(request):
    if request.method=='GET':
        catalog = store.form_catalog(
            editing=request.GET.get('editing')=='1',
            include_definitions=request.GET.get('includeDefinitions')=='1',
        )
        if request.GET.get('includeDefinitions')=='1':
            forms, templates = catalog
            return _response({'forms': forms, 'templates': templates})
        return _response({'forms':catalog})
    if len(request.body)>1000:
        raise InvalidReview('The form title is too long.')
    try: value=json.loads(request.body)
    except (ValueError,UnicodeDecodeError): raise InvalidReview('Enter a form title.')
    if not isinstance(value,dict) or set(value)!={'title','requestId'}:
        raise InvalidReview('Enter the title and save identifier for the new form.')
    from coach_api.quality_review_template import _text
    from coach_api.quality_feedback_catalog import new_definition
    title=_text(value['title'],160)
    if not title:
        raise InvalidReview('Enter a form title.')
    request_id=str(UUID(value['requestId']))
    # The request identifier also gives retries the same stable form identity.
    kind='FORM_CUSTOM_'+UUID(request_id).hex.upper()
    definition=clean_definition(new_definition(kind,title))
    saved=store.save_template(definition,expected=0,request_id=request_id,
        actor=request.quality_actor['id'],publish=False)
    return _response({'template':saved},201)
