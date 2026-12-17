"""Canonical PostgreSQL collection reads: page identities before hydration.

Full unpaginated/editor and library contracts remain with their existing owners.
The global programme projection deliberately retains its legacy fields rather
than adopting the narrower scoped-programme contract.
"""
from curriculum_api.catalogue.domain.values import clean_str, parse_int
from curriculum_api.catalogue.domain import read_contracts as contracts
from curriculum_api.catalogue.application import component_catalogue, component_projection
from curriculum_api.catalogue.infrastructure import component_composition as bindings
from curriculum_api.catalogue.infrastructure import content_runtime
from curriculum_api.catalogue.infrastructure.component_reads import live_component_rows_without_content, normalised_component_types, COMPONENT_TYPE_SQL
from curriculum_api.catalogue.infrastructure.cache_access import cached_curriculum_value
from curriculum_api.catalogue.api.http_cache import query_list
from curriculum_api.catalogue.api.http_cache import encode_json_entry, conditional_json_response
from django.db import connection
from django.http import JsonResponse
import hashlib
import json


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


def selected_ids(modules, types, page, size, *, compact=False):
    clauses = [bindings.archive_state.live_sql('component'),
               "lower(btrim(component.status)) not in ('inactive', 'archived')",
               "replace(coalesce(component.type, ''), '-', '_') <> all(%s::text[])"]
    params = [sorted(contracts.RETIRED_COMPONENT_TYPES)]
    if modules:
        clauses.append('component.module_catalogue_id = any(%s::text[])')
        params.append(modules)
    if types:
        type_sql = COMPONENT_TYPE_SQL if compact else "replace(lower(btrim(coalesce(component.type::text, ''))), '-', '_')"
        clauses.append(f'{type_sql} = any(%s::text[])')
        params.append(list(types))
    table = content_runtime.learning_read_table(bindings.AUTHORING_COMPONENTS_TABLE)
    source = f'from {table} component where ' + ' and '.join(f'({part})' for part in clauses)
    with connection.cursor() as cursor:
        if page is not None:
            # Count and page identities share one statement snapshot, including
            # out-of-range pages. Only narrow ordering columns are materialized.
            cursor.execute('with matched as materialized (select component.id, component.updated_at, component.display_order '
                           + source + ') select (select count(*) from matched), array(select id from matched '
                           + 'order by updated_at desc nulls first, display_order, id limit %s offset %s)',
                           [*params, size, (page - 1) * size])
            total, ids = cursor.fetchone()
            return list(ids), total
        cursor.execute('select component.id ' + source
                       + ' order by component.updated_at desc nulls first, component.display_order, component.id', params)
        ids = [row[0] for row in cursor.fetchall()]
    return ids, len(ids)


def hydrated_rows(ids, modules, programme, omit, types, *, bounded=True):
    if not ids:
        return []
    scoped_programme = programme and bool(modules)
    if omit:
        rows = live_component_rows_without_content(
            modules, component_ids=ids if bounded else None,
            preserve_live_legacy=not modules,
            allow_global=True,
            keep_keys=(contracts.PROGRAMME_PAGE_SETTING_KEYS + contracts.COMPONENT_DERIVED_SETTING_KEYS) if scoped_programme else None,
            exclude_columns=contracts.PROGRAMME_VIEW_EXCLUDED_COLUMNS if scoped_programme else (), types=types,
            AUTHORING_COMPONENTS_TABLE=bindings.AUTHORING_COMPONENTS_TABLE,
            COMPONENT_CONTENT_SETTING_KEYS=contracts.COMPONENT_CONTENT_SETTING_KEYS,
            COMPONENT_DB_OMITTED_KEYS_COLUMN=contracts.COMPONENT_DB_OMITTED_KEYS_COLUMN,
            COMPONENT_FULL_READ_PAGE_ROWS=contracts.COMPONENT_FULL_READ_PAGE_ROWS,
            archive_live_sql=bindings.archive_state.live_sql,
            column_names=content_runtime.column_names, database_vendor=lambda: connection.vendor,
            ensure_module_authoring_tables=bindings.ensure_module_authoring_tables,
            learning_read_table=content_runtime.learning_read_table, open_cursor=connection.cursor,
            quote_ident=content_runtime.quote_ident, rows_as_dicts=content_runtime.rows_as_dicts,
        )
    else:
        rows = None
    if rows is None:
        rows = bindings.authoring_fetch_all(bindings.AUTHORING_COMPONENTS_TABLE, 'id = any(%s::text[])', [ids], 'display_order, id')
    elif not modules:
        # Full global authoring reads attach canonical KSB items before DTO
        # construction. Preserve that precedence over inferred projection rows.
        from .authoring_runtime import complete_authoring_rows
        rows = complete_authoring_rows(bindings.AUTHORING_COMPONENTS_TABLE, rows)
    omitted = {str(row['id']): row.pop(contracts.COMPONENT_DB_OMITTED_KEYS_COLUMN, []) for row in rows}
    module_ids = sorted({str(row['module_catalogue_id']) for row in rows if row.get('module_catalogue_id')})
    week_ids = sorted({str(row['week_id']) for row in rows if row.get('week_id')})
    def related(table, where='', params=None, *args, **kwargs):
        if table == bindings.AUTHORING_KSB_MAPPINGS_TABLE and not modules:
            fallback_ids = [str(row['id']) for row in rows if not row.get('ksb_mappings')]
            if not fallback_ids:
                return []
            return bindings.authoring_fetch_all(table, 'component_id = any(%s::text[])', [fallback_ids], *args, **kwargs)
        if not bounded:
            return bindings.authoring_fetch_all(table, where, params, *args, **kwargs)
        key, values = {
            bindings.AUTHORING_MODULES_TABLE: ('module_catalogue_id', module_ids),
            bindings.AUTHORING_WEEKS_TABLE: ('id', week_ids),
            bindings.AUTHORING_KSB_MAPPINGS_TABLE: ('component_id', ids),
        }[table]
        return bindings.authoring_fetch_all(table, f'{key} = any(%s::text[])', [values], *args, **kwargs)
    result = component_catalogue._component_builder_rows(
        modules, rows,
        mapping_exclude_columns=contracts.PROGRAMME_VIEW_EXCLUDED_MAPPING_COLUMNS if scoped_programme else None,
        component_types=types,
        AUTHORING_KSB_MAPPINGS_TABLE=bindings.AUTHORING_KSB_MAPPINGS_TABLE,
        AUTHORING_MODULES_TABLE=bindings.AUTHORING_MODULES_TABLE,
        AUTHORING_WEEKS_TABLE=bindings.AUTHORING_WEEKS_TABLE,
        active_component_rows=bindings.active_component_rows, active_mapping_rows=bindings.active_mapping_rows,
        active_week_rows=bindings.active_week_rows, authoring_fetch_all=related,
        component_builder_response=bindings.component_builder_response,
        ensure_module_authoring_tables=bindings.ensure_module_authoring_tables,
        live_component_rows_paged=bindings.live_component_rows_paged,
        mappings_with_inferred_sources=bindings.mappings_with_inferred_sources,
    )
    if scoped_programme:
        return component_projection.component_rows_for_programme_page(result, already_omitted={
            str(row['id']): omitted.get(str(row['id'])) or list(contracts.PROGRAMME_VIEW_EXCLUDED_COLUMNS) for row in rows})
    if omit:
        result = component_projection.component_rows_without_content(result)
        for row in result:
            lost = omitted.get(str(row['id'])) or []
            if lost:
                row[contracts.COMPONENT_SETTINGS_OMITTED_FLAG] = [key for key in contracts.COMPONENT_CONTENT_SETTING_KEYS
                    if key in lost or key in row.get(contracts.COMPONENT_SETTINGS_OMITTED_FLAG, [])]
    return component_projection.component_rows_for_programme_page(result) if programme else result


def optimized_collection_response(request):
    if request.method != 'GET' or connection.vendor != 'postgresql':
        return None
    modules, page, size, programme, omit, types = collection_options(request)
    if page is None and (modules or not omit):
        return None
    # Historical schemas retain their original compatibility reader.
    columns = content_runtime.column_names(bindings.AUTHORING_COMPONENTS_TABLE)
    if not {'status', 'updated_at', 'settings_json'} <= columns or columns & {'deleted_at', 'isDeleted', 'isProgrammeDeleted'}:
        return None
    def build():
        ids, total = selected_ids(modules, types, page, size, compact=omit)
        payload = {'schema': 'curriculum', 'count': total,
                   'results': hydrated_rows(ids, modules, programme, omit, types, bounded=page is not None)}
        if page is not None:
            payload.update(page=page, pageSize=size, pages=(total + size - 1) // size,
                           hasNext=page * size < total, hasPrevious=page > 1)
        return payload
    if page is not None:
        return JsonResponse(build())
    key = hashlib.sha256(json.dumps([modules, programme, omit, types]).encode()).hexdigest()
    entry = cached_curriculum_value('components-selected-v1:' + key, lambda: encode_json_entry(build()))
    return conditional_json_response(request, entry)
