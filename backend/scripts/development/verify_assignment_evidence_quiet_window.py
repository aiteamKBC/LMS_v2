"""Independent read-only verification of the approved evidence-link repair."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path

from relink_assignment_evidence import connect, digest, evidence, guards


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def stable(rows):
    return sorted(json.dumps(row, sort_keys=True) for row in rows)


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('folder', type=Path)
    folder = parser.parse_args().folder.resolve()
    if not folder.is_relative_to((Path(os.environ['LOCALAPPDATA']) / 'LMSPrivateBackups').resolve()):
        raise RuntimeError('Restricted evidence folder required')
    previous = Path((folder / 'previous-folder.txt').read_text().strip())
    after = folder / 'after'
    rehearsal, commit = (read(folder / ('evidence-lineage-' + name + '.json')) for name in ('rehearsal', 'commit'))
    if not (rehearsal['status'] == commit['status'] == 'PASS' and rehearsal['rollback_verified']
            and commit['committed'] and rehearsal['digest'] == commit['digest']):
        raise RuntimeError('Matching successful rehearsal and commit required')
    manifest = read(folder / 'evidence-lineage-manifest.private.json')
    protected = read(folder / 'commit-evidence-protection.private.json')
    current = connect('development')
    try:
        actual = evidence(current)
        observed_guards = guards(current)
        changed_tables = [key for key in protected['protected_tables']
                          if observed_guards[key] != protected['protected_tables'][key]]
        if digest(actual) != protected['evidence_expected_digest']:
            raise RuntimeError('Independent evidence preservation check differs')
        if any(actual[row['after']['id']] != row['after'] for row in manifest):
            raise RuntimeError('Evidence postimage differs')
        external_reading = None
        if changed_tables:
            # Do not pretend live study time is unchanged or revert it. Retain
            # the raw mismatch and require a complete revision-chain proof that
            # reconstructs the exact whole-table baseline, with no other drift.
            if changed_tables != ['learner_progress_entries']:
                raise RuntimeError('Unexpected protected-table drift')
            candidates = read(folder / 'intervening-progress-candidates.private.json')
            if len(candidates) != 1:
                raise RuntimeError('Reading drift identity is unverified')
            progress_id = candidates[0]['record']['id']
            since = datetime.fromtimestamp((folder / 'commit-evidence-protection.private.json').stat().st_mtime, timezone.utc)
            revisions = current.execute('''SELECT before_snapshot,after_snapshot,changed_at
                FROM "Learner".learner_activity_revisions WHERE progress_id=%s
                AND source_system='progress_update' AND changed_at >= %s ORDER BY changed_at''',
                [progress_id, since]).fetchall()
            row = current.execute('SELECT to_jsonb(p) record FROM "Learner".learner_progress_entries p WHERE id=%s',
                                  [progress_id]).fetchone()['record']
            allowed = {'actual_seconds', 'feed_occurred_at', 'reporting_ended_at', 'source_payload', 'ssot_updated_at'}
            if not revisions or row != revisions[-1]['after_snapshot']:
                raise RuntimeError('Current reading record lacks exact audit history')
            for index, revision in enumerate(revisions):
                before, following = revision['before_snapshot'], revision['after_snapshot']
                if index and before != revisions[index-1]['after_snapshot']:
                    raise RuntimeError('Reading revision chain is incomplete')
                changes = {key for key in before.keys() | following.keys() if before.get(key) != following.get(key)}
                if changes - allowed or before['kind'] != 'weekly_page_reading' or before['source_system'] != 'studio_weekly_reading':
                    raise RuntimeError('Intervening change is not isolated reading-time activity')
            if current.execute('SELECT count(*) n FROM "Learner".learning_reflection_submissions WHERE progress_entry_id=%s',
                               [progress_id]).fetchone()['n']:
                raise RuntimeError('Intervening reading record has a submission relationship')
            from psycopg.types.json import Jsonb
            reconstructed = current.execute('''SELECT count(*) n,md5(string_agg(h,'' ORDER BY h)) hash
                FROM (SELECT md5((CASE WHEN id=%s THEN %s::jsonb ELSE to_jsonb(p) END)::text) h
                FROM "Learner".learner_progress_entries p) x''',
                [progress_id, Jsonb(revisions[0]['before_snapshot'])]).fetchone()
            if reconstructed != protected['protected_tables']['learner_progress_entries']:
                raise RuntimeError('Reading revisions do not explain the complete ledger drift')
            (folder / 'verified-postcommit-reading-revisions.private.json').write_text(
                json.dumps(revisions, default=str, indent=2), encoding='utf-8')
            external_reading = {'records': 1, 'audit_revisions': len(revisions),
                'additional_seconds_after_commit': row['actual_seconds'] - revisions[0]['before_snapshot']['actual_seconds'],
                'full_ledger_baseline_reconstructed': True, 'grades_and_acceptance_unchanged': True,
                'submission_relationships': 0, 'retained_without_rewrite': True}
    finally:
        current.close()
    inventories = {}
    for environment in ('production', 'development'):
        before, final = (read(path / (environment + '-inventory.private.json')) for path in (folder, after))
        if any(stable(before[key]) != stable(final[key]) for key in ('owners', 'submissions', 'progress', 'plan', 'catalogue')):
            raise RuntimeError('Assignment inputs changed during the quiet window')
        inventories[environment] = final
    learners = read(after / 'learners.private.json')
    approved = {r['uuid'] for r in read(previous / 'acceptance-per-learner.private.json') if r['approved_exception']}
    if len(learners) != 538 or len(approved) != 25:
        raise RuntimeError('Shared population or approved exceptions changed')
    for inventory in inventories.values():
        if any(r['uuid'] in approved for key in ('submissions', 'progress', 'plan') for r in inventory[key]):
            raise RuntimeError('Approved empty exception changed')
    protected_ids = {repair['submission'] for name in ('protected-repair-owners.private.json',
        'additional-protected-repairs.private.json', 'followup-protected-repairs.private.json')
        for owner in read(previous / name) for repair in owner['repairs']}
    protected_ids.update(r['submission']['id'] for r in read(previous / 'repair-manifest.private.json'))
    old = {r['record']['id']: r for r in read(previous / 'final-inventory/development-inventory.private.json')['submissions']}
    new = {r['record']['id']: r for r in inventories['development']['submissions']}
    if len(protected_ids) != 81 or any(old[key] != new[key] for key in protected_ids):
        raise RuntimeError('One of the 81 verified repairs changed')
    summary = read(after / 'summary.json')
    if summary['submission_comparison'] != {'equal_common_fields': 745, 'dev_only': 1}:
        raise RuntimeError('Submission parity changed')
    retained = [difference['id'] for row in learners for difference in row['differences']
                if difference['category'] == 'dev_only']
    if len(retained) != 1 or old[retained[0]] != new[retained[0]]:
        raise RuntimeError('Retained Dev-only draft changed')
    references = []
    for environment in ('production', 'development'):
        value = read(after / (environment + '-attachments.private.json'))
        references.append({(r['uuid'], r['submission'], r.get('filename')):
                           {**r, 'matches': sorted(r.get('matches', []), key=lambda x: x['id'])}
                           for r in value['references']})
    source, target = references
    differences = [{'source': source.get(key), 'development': target.get(key)}
                   for key in source.keys() | target.keys() if source.get(key) != target.get(key)]
    (folder / 'attachment-differences-after.private.json').write_text(json.dumps(differences, indent=2), encoding='utf-8')
    result = {'status': 'DATABASE CORRECTION VERIFIED; ACCEPTANCE BLOCKERS REMAIN',
              'shared_learners_audited': len(learners), 'affected_learners': len({r['source']['uuid'] for r in manifest}),
              'evidence_component_references_restored': len(manifest), 'plan_pointers_restored': commit['new_plan_pointers'],
              'prior_submission_repairs_preserved': len(protected_ids), 'submission_comparison': summary['submission_comparison'],
              'dev_only_draft_unchanged': True,
              'approved_exceptions_preserved': len(approved), 'protected_table_fingerprints_match': not changed_tables,
              'changed_protected_tables': changed_tables, 'verified_external_reading_activity': external_reading,
              'all_evidence_postimages_match': True, 'assignment_inputs_unchanged': True,
              'remaining_attachment_reference_differences': len(differences),
              'attachment_metadata_states': read(after / 'attachment-summary.json'),
              'object_bytes': 'NOT VERIFIED: approved storage access unavailable',
              'authenticated_api_ui': 'NOT VERIFIED: approved session and verified Dev runtime required',
              'production_writes': False, 'deployment': 'NOT PERFORMED', 'ticket': 'OPEN'}
    (folder / 'independent-postcommit-summary.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
