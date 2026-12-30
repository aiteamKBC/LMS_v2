"""HTTP half of the canonical component collection: request options and the cached response.

The paged identity and hydration reads stay in catalogue.infrastructure.component_collection,
read through the module at call time.
"""
import hashlib
import json

from django.db import connection
from django.http import JsonResponse

from curriculum_api.catalogue.domain.values import clean_str, parse_int
from curriculum_api.catalogue.api.http_cache import query_list
from curriculum_api.catalogue.api.http_cache import encode_json_entry, conditional_json_response
from curriculum_api.catalogue.infrastructure import component_collection as collection
from curriculum_api.catalogue.infrastructure.component_reads import normalised_component_types
from curriculum_api.catalogue.infrastructure.cache_access import cached_curriculum_value


def collection_options(request):
    modules = sorted({clean_str(value) for value in (
        request.GET.get('module_catalogue_ids') or request.GET.get('moduleCatalogueIds') or '').split(',') if clean_str(value)})
    raw_page = clean_str(request.GET.get('page'))
    raw_size = clean_str(request.GET.get('page_size') or request.GET.get('pageSize'))
    page = max(1, parse_int(raw_page, 1)) if raw_page or raw_size else None
    size = min(250, max(1, parse_int(raw_size, 50)))
    programme = 'programme' in query_list(request, 'fields')
    omit = programme or 'content' in query_list(request, 'omit')
    # Global collection historically ignores types; scoped clients use them.
    types = normalised_component_types(part for value in query_list(request, 'types') for part in str(value).split(',')) if modules else ()
    return modules, page, size, programme, omit, types


def optimized_collection_response(request):
    if request.method != 'GET' or connection.vendor != 'postgresql':
        return None
    modules, page, size, programme, omit, types = collection_options(request)
    if page is None and (modules or not omit):
        return None
    # Historical schemas retain their original compatibility reader.
    columns = collection.content_runtime.column_names(collection.bindings.AUTHORING_COMPONENTS_TABLE)
    if not {'status', 'updated_at', 'settings_json'} <= columns or columns & {'deleted_at', 'isDeleted', 'isProgrammeDeleted'}:
        return None
    def build():
        ids, total = collection.selected_ids(modules, types, page, size, compact=omit)
        payload = {'schema': 'curriculum', 'count': total,
                   'results': collection.hydrated_rows(ids, modules, programme, omit, types, bounded=page is not None)}
        if page is not None:
            payload.update(page=page, pageSize=size, pages=(total + size - 1) // size,
                           hasNext=page * size < total, hasPrevious=page > 1)
        return payload
    if page is not None:
        return JsonResponse(build())
    key = hashlib.sha256(json.dumps([modules, programme, omit, types]).encode()).hexdigest()
    entry = cached_curriculum_value('components-selected-v1:' + key, lambda: encode_json_entry(build()))
    return conditional_json_response(request, entry)
