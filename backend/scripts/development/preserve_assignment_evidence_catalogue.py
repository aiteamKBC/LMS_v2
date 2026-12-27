"""Mirror known source evidence identities without inventing filename bindings.

This opt-in restoration path preserves source ambiguity. It does not certify a
download, choose one duplicate filename, or relink older evidence to a new attempt.
"""

LEDGER_FIELDS = ('accepted', 'component_ref', 'kind', 'attempt', 'time_taken',
    'actual_seconds', 'reported_time', 'submitted_at', 'reporting_month', 'started_at',
    'verified_seconds', 'feedback', 'grade', 'points', 'expected_otjh',
    'claimed_seconds', 'passed', 'deleted_at', 'component_type', 'time_tracking_source')


def select_candidates(candidates, component, activity):
    if not candidates:
        raise RuntimeError('Source filename has no known owner evidence identity')
    if len({row['id'] for row in candidates}) != len(candidates):
        raise RuntimeError('Duplicate evidence UUID in source catalogue')
    matching = [row for row in candidates
                if (bool(component) and row.get('component_ref') == component)
                or (bool(activity) and row.get('section_ref') == activity)]
    # All candidates within the source activity are preserved, not one guessed
    # object. Cross-context entries are permitted only when already mapped in Dev.
    return matching or candidates, bool(matching)


def verify_existing(source, target, owner_id, progress_id):
    if target['learner_profile_id'] != owner_id:
        raise RuntimeError('Existing evidence belongs to a different canonical learner')
    common = source.keys() & target.keys() - {'progress_entry_id'}
    if any(source[key] != target[key] for key in common):
        raise RuntimeError('Existing evidence identity or source metadata differs')
    if target['progress_entry_id'] != progress_id:
        raise RuntimeError('Existing evidence ledger mapping differs')


def read_catalogue(p, uuid, filenames):
    return [row['record'] for row in p.execute('''SELECT to_jsonb(e) record
        FROM "Learner".evidence_files e JOIN ONLY "Learner".learners l
          ON l.enrolment_id::text=e.learner_id::text AND l.learner_type=e.learner_kind
        WHERE l.uuid::text=%s AND e.original_filename=ANY(%s) ORDER BY e.id''',
        [uuid, sorted(set(filenames))])]


def existing_progress_mapping(p, d, source_id, uuid):
    if source_id is None:
        return None
    source = p.execute('''SELECT to_jsonb(p) record,l.uuid::text FROM "Learner".learner_progress_entries p
        JOIN ONLY "Learner".learners l ON l.id=p.learner_id WHERE p.id=%s''', [source_id]).fetchone()
    if not source or source['uuid'] != uuid:
        raise RuntimeError('Source evidence ledger owner is unverified')
    records = d.execute('''SELECT to_jsonb(p) record FROM "Learner".learner_progress_entries p
        JOIN ONLY "Learner".learners l ON l.id=p.learner_id
        WHERE l.uuid::text=%s AND p.component_ref IS NOT DISTINCT FROM %s
          AND p.component_type IS NOT DISTINCT FROM %s''',
        [uuid, source['record']['component_ref'], source['record']['component_type']]).fetchall()
    matches = [row['record'] for row in records if all(
        row['record'].get(key) == source['record'].get(key) for key in LEDGER_FIELDS)]
    if len(matches) != 1:
        raise RuntimeError('Source evidence ledger has no unique canonical equivalent')
    return matches[0]['id']


def prepare(p, d, submission, uuid, owner, columns):
    filenames = submission.get('evidence_files') or []
    if not all(isinstance(name, str) and name for name in filenames):
        raise RuntimeError('Unsupported source evidence representation')
    catalogue = read_catalogue(p, uuid, filenames)
    attachments, seen = [], set()
    for filename in dict.fromkeys(filenames):
        selected, same_context = select_candidates(
            [row for row in catalogue if row['original_filename'] == filename],
            submission['component_ref'], submission['activity_id'])
        for source in selected:
            if source['id'] in seen:
                continue
            seen.add(source['id'])
            target = d.execute('SELECT to_jsonb(e) record FROM "Learner".evidence_files e WHERE id::text=%s',
                               [source['id']]).fetchone()
            mapped_progress = existing_progress_mapping(p, d, source['progress_entry_id'], uuid)
            if target:
                verify_existing(source, target['record'], owner['id'], mapped_progress)
                insert = None
            else:
                if not same_context:
                    raise RuntimeError('Unmapped cross-context evidence requires a separate restoration')
                if source['status'] != 'approved' or source['container'] != 'evidence-approved':
                    raise RuntimeError('Evidence source lifecycle is unverified')
                if source['progress_entry_id'] is not None:
                    raise RuntimeError('New evidence with historical progress needs a separate restoration')
                if d.execute('SELECT id FROM "Learner".evidence_files WHERE blob_name=%s', [source['blob_name']]).fetchall():
                    raise RuntimeError('Source blob already has another Dev evidence identity')
                from rehearse_accepted_assignments import owned_plan
                plans = owned_plan(d, owner['id'], source['component_ref'])
                if len(plans) != 1 or plans[0]['component_id'] != submission['component_ref']:
                    raise RuntimeError('Evidence canonical component ownership is unverified')
                insert = {key: value for key, value in source.items() if key in columns}
                insert.update(learner_profile_id=owner['id'], plan_component_id=plans[0]['plan_component_id'],
                              progress_entry_id=None)
            attachments.append({'source': {**{key:source[key] for key in
                ('id','blob_name','original_filename','size_bytes','content_type','section_ref','component_ref')},
                'record':source}, 'insert':insert, 'retained_progress_id':mapped_progress})
    return attachments, catalogue
