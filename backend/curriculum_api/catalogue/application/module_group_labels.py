"""Refresh module placement labels without rebuilding cached authoring content."""


def refresh_module_groups(modules, *, read_module_groups):
    def identity(module):
        if module.get('isFreeCourse'):
            return ''
        # A delivery may share its content catalogue with another delivery.
        # Its own identity, when supplied, owns the placement.
        return str(module.get('deliveryModuleId') or module.get('moduleCatalogueId')
                   or module.get('catalogueId') or '').strip()

    ids = sorted({identity(module) for module in modules if identity(module)})
    if not ids:
        return modules
    current = {str(row['module_catalogue_id']): row for row in read_module_groups(ids)}
    refreshed = []
    for module in modules:
        row = current.get(identity(module))
        if row is None or module.get('isFreeCourse'):
            refreshed.append(module)
            continue
        placement = {'groupId': row.get('group_id') or '', 'group': row.get('group_name') or ''}
        # Never mutate the shared cached object, including its nested metadata.
        item = {**module, **placement}
        if 'tutor_id' in row:
            # The tutor by modules.tutor_id (FK to curriculum.tutors): the catalogue
            # filters by this id, never by the name, which two tutors may share.
            item['tutorId'] = str(row.get('tutor_id') or '')
            item['tutor'] = row.get('tutor_name') or ''
        if isinstance(module.get('deliveryMetadata'), dict):
            item['deliveryMetadata'] = {**module['deliveryMetadata'], **placement}
        refreshed.append(item)
    return refreshed
