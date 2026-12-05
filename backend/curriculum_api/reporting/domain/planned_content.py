"""Select current planned content without changing historical achievement reads."""
from curriculum_api.catalogue.domain.archive_policy import programme_deleted_row
from curriculum_api.catalogue.domain.values import clean_str


def active_planned_content(modules, weeks, components, mappings):
    modules = [row for row in modules if not programme_deleted_row(row)]
    module_ids = {clean_str(row.get('module_catalogue_id')) for row in modules}
    weeks = [row for row in weeks if clean_str(row.get('module_catalogue_id')) in module_ids
             and not programme_deleted_row(row)]
    week_ids = {clean_str(row.get('id')) for row in weeks}
    components = [row for row in components
                  if clean_str(row.get('module_catalogue_id')) in module_ids
                  and (not clean_str(row.get('week_id')) or clean_str(row.get('week_id')) in week_ids)
                  and not programme_deleted_row(row)]
    component_ids = {clean_str(row.get('id')) for row in components}
    mappings = [row for row in mappings if clean_str(row.get('component_id')) in component_ids
                and not programme_deleted_row(row)]
    return modules, weeks, components, mappings
