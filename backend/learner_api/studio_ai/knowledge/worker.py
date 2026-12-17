"""Studio mode of the existing knowledge worker; periodic scoped reconciliation."""
import json
import time
from pathlib import Path
from django.core.management.base import CommandError
from django.db import close_old_connections
from knowledge_base.jobs import make_throttle, worker_identity
from .indexing import Indexer
from .store import decoded


def run(options, output):
    if not options.get('studio_module'):
        raise CommandError('Supply --studio-module for each explicitly approved curriculum module.')
    indexer = Indexer(modules=options['studio_module'])
    embedding_profile = None
    if options.get('studio_profile'):
        embedding_profile = indexer.store.one("SELECT * FROM studio_knowledge.embedding_profiles WHERE id=%s AND state IN ('candidate','active')", [options['studio_profile']])
        if not embedding_profile or embedding_profile['provider'] != 'openai':
            raise CommandError('Choose an existing approved OpenAI embedding profile; mock profiles are test-only.')
    throttle = make_throttle()
    identity, _, _ = worker_identity()
    output.write('Studio worker initialized; discovery and jobs are scoped to explicit modules.')
    last_scan = 0
    while True:
        close_old_connections()
        if time.monotonic() - last_scan >= 60:
            for module in options['studio_module']:
                indexer.reconcile(module, embedding_profile)
            last_scan = time.monotonic()
        if options.get('studio_manifest'):
            entries = json.loads(Path(options['studio_manifest']).read_text(encoding='utf-8'))
            if any(indexer.association(e['source_id'])['module_id'] not in options['studio_module'] for e in entries):
                raise CommandError('The manifest includes a module outside this command scope.')
            indexer.approve(entries)
            for module in options['studio_module']:
                indexer.enqueue(module, embedding_profile)
            options['studio_manifest'] = None
        if options.get('studio_review'):
            rows = indexer.store.rows('''SELECT s.id,s.module_id,s.week_id,s.component_id,s.source_kind,s.field_locator,
                encode(s.canonical_revision_sha256,'hex') AS revision,s.storage_stamp,s.local_index_state,s.external_processing_state,s.state
                FROM studio_knowledge.source_associations s JOIN studio_knowledge.documents d ON d.id=s.document_id
                WHERE s.module_id=ANY(%s) AND d.environment_namespace=%s ORDER BY s.module_id,s.week_id,s.id''', [options['studio_module'],indexer.namespace])
            output.write(json.dumps(rows, default=str, indent=2))
            return
        throttle()
        outcome = indexer.run_one()
        output.write(json.dumps({'worker':identity,'outcome':outcome or 'idle'}))
        if not options['loop']:
            return
        if outcome is None:
            time.sleep(5)
