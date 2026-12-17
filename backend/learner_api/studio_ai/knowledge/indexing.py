"""Durable derived jobs using the existing worker's lease/backoff conventions.

All entry points run in a background management command, never a learner request.
"""
import json
import time
import uuid
from . import config
from .catalog import Catalog, withheld
from .extraction import NativeFiles, NeedsReview, extract, recipe
from .provider import OpenAIEmbeddings, validate_vectors
from .store import Store, decoded
from .text import CHUNKER, INPUT_RECIPE, NORMALIZER, canonical, digest, validate_scope


class LeaseLost(RuntimeError):
    pass


def profile(store, *, provider='openai', model='text-embedding-3-small', dimensions=1536, revision='owner-generation-1'):
    return store.one('''INSERT INTO studio_knowledge.embedding_profiles(provider,model,model_revision,dimensions,input_recipe_sha256,state)
        VALUES(%s,%s,%s,%s,%s,'candidate') ON CONFLICT(provider,model,model_revision,dimensions,input_recipe_sha256)
        DO UPDATE SET model=excluded.model RETURNING *''', [provider,model,revision,dimensions,INPUT_RECIPE])


class Indexer:
    def __init__(self, store=None, files=None, catalog=None, modules=None):
        self.store = store or Store()
        self.catalog = catalog or Catalog(self.store)
        self.files = files or NativeFiles()
        self.namespace = config.namespace()
        self.modules = modules

    def reconcile(self, module, embedding_profile=None):
        scan = uuid.uuid4()
        with self.store.atomic():
            self.store.rows('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ['studio-scan:' + self.namespace + ':' + module])
            sources = self.catalog.scan(module,self.namespace)
            stamps, payload = {}, []
            for source in sources:
                blocked = source['resolver']=='curriculum_upload' and (digest(source['key']).hex() in withheld() or source.get('rejected'))
                stamp = None
                if source['resolver']=='curriculum_upload' and not blocked:
                    if source['key'] not in stamps:
                        try:
                            stamps[source['key']] = self.files.stamp(source)
                        except Exception:
                            stamps[source['key']] = None
                    stamp = stamps[source['key']]
                    blocked = stamp is None
                payload.append(dict(module_id=module,week_id=source['week_id'],component_id=source['component_id'],
                    source_kind=source['kind'],field_locator=source['field'],members=source['members'],key=source['key'],
                    resolver=source['resolver'],revision=source['revision'].hex(),stamp=stamp,state='quarantined' if blocked else 'stale'))
            data = canonical(payload)
            self.store.rows('''INSERT INTO studio_knowledge.documents(environment_namespace,resolver_kind,canonical_key)
                SELECT DISTINCT %s,resolver,key FROM jsonb_to_recordset(%s::jsonb) x(resolver text,key text)
                ON CONFLICT(environment_namespace,resolver_kind,canonical_key) DO NOTHING''',[self.namespace,data])
            changed = "(s.canonical_revision_sha256<>excluded.canonical_revision_sha256 OR s.storage_stamp IS DISTINCT FROM excluded.storage_stamp OR s.state='withdrawn' OR excluded.state='quarantined')"
            self.store.rows(f'''INSERT INTO studio_knowledge.source_associations AS s(module_id,week_id,component_id,source_kind,field_locator,
                member_component_ids,document_id,canonical_revision_sha256,storage_stamp,state,last_seen_scan)
                SELECT x.module_id,x.week_id,x.component_id,x.source_kind,x.field_locator,x.members,d.id,decode(x.revision,'hex'),x.stamp,x.state,%s
                FROM jsonb_to_recordset(%s::jsonb) x(module_id text,week_id text,component_id text,source_kind text,field_locator text,
                    members text[],key text,resolver text,revision text,stamp text,state text)
                JOIN studio_knowledge.documents d ON d.environment_namespace=%s AND d.resolver_kind=x.resolver AND d.canonical_key=x.key
                ON CONFLICT(module_id,week_id,component_id,source_kind,field_locator,document_id) DO UPDATE SET
                last_seen_scan=excluded.last_seen_scan,observed_at=now(),member_component_ids=excluded.member_component_ids,
                canonical_revision_sha256=excluded.canonical_revision_sha256,storage_stamp=excluded.storage_stamp,
                state=CASE WHEN {changed} THEN excluded.state ELSE s.state END,
                local_index_state=CASE WHEN {changed} THEN 'pending' ELSE s.local_index_state END,
                external_processing_state=CASE WHEN {changed} THEN 'pending' ELSE s.external_processing_state END,
                invalidated_at=CASE WHEN {changed} THEN now() ELSE s.invalidated_at END''',[scan,data,self.namespace])
            self.store.rows('''UPDATE studio_knowledge.source_associations s SET state='withdrawn',local_index_state='pending',
                external_processing_state='pending',invalidated_at=now() FROM studio_knowledge.documents d
                WHERE s.document_id=d.id AND d.environment_namespace=%s AND s.module_id=%s AND s.last_seen_scan<>%s''', [self.namespace,module,scan])
        self.enqueue(module, embedding_profile)
        return len(payload)

    def approve(self, entries):
        """Explicit review manifest; no default grant and no inferred page range."""
        with self.store.atomic():
            ids = [str(entry['source_id']) for entry in entries]
            if len(ids) != len(set(ids)):
                raise NeedsReview('duplicate_approval_source')
            rows = self.store.rows('''SELECT s.*,d.environment_namespace,d.resolver_kind,d.canonical_key,
                studio_knowledge.source_revision(s.module_id,s.week_id,s.component_id) AS live_revision
                FROM studio_knowledge.source_associations s JOIN studio_knowledge.documents d ON d.id=s.document_id
                WHERE s.id=ANY(%s::uuid[]) ORDER BY s.id FOR UPDATE OF s''',[ids])
            by_id = {str(row['id']):row for row in rows}
            approved = []
            for entry in entries:
                row = by_id.get(str(entry['source_id']))
                if not row or row['state'] == 'quarantined' or row['environment_namespace'] != self.namespace:
                    raise NeedsReview('source_not_approvable')
                scope = validate_scope(entry['scope'], file=row['resolver_kind'] == 'curriculum_upload')
                if (entry['revision'] != bytes(row['canonical_revision_sha256']).hex()
                        or row['live_revision'] is None or bytes(row['live_revision']) != bytes(row['canonical_revision_sha256'])
                        or entry.get('storage_stamp') != row['storage_stamp']):
                    raise NeedsReview('approval_revision_conflict')
                if not entry.get('approval_ref') or type(entry.get('external_processing')) is not bool:
                    raise NeedsReview('approval_evidence_required')
                source = self.catalog.lookup(row)
                if source is None or (row['resolver_kind'] == 'curriculum_upload' and self.files.stamp(source) != row['storage_stamp']):
                    raise NeedsReview('approval_source_changed')
                if row['resolver_kind'] == 'curriculum_upload' and digest(row['canonical_key']).hex() in withheld():
                    raise NeedsReview('withheld_source')
                approved.append(dict(id=str(row['id']),scope=scope,scope_hash=digest(canonical(scope)).hex(),
                    reference=entry['approval_ref'],external='approved' if entry['external_processing'] else 'denied',
                    revision=bytes(row['canonical_revision_sha256']).hex(),recipe=recipe(scope)[0].hex(),stamp=row['storage_stamp']))
            payload = canonical(approved)
            self.store.rows('''UPDATE studio_knowledge.source_associations s SET scope_manifest=x.scope,
                scope_manifest_sha256=decode(x.scope_hash,'hex'),approval_ref=x.reference,local_index_state='approved',
                external_processing_state=x.external,state='stale',invalidated_at=now()
                FROM jsonb_to_recordset(%s::jsonb) x(id uuid,scope jsonb,scope_hash text,reference text,external text)
                WHERE s.id=x.id''',[payload])
            self.store.rows('''UPDATE studio_knowledge.index_jobs j SET state='queued',attempts=0,next_attempt_at=now(),last_error_code=NULL
                FROM jsonb_to_recordset(%s::jsonb) x(id uuid,revision text,recipe text,stamp text)
                WHERE j.source_association_id=x.id AND j.expected_source_revision=decode(x.revision,'hex')
                AND j.recipe_sha256=decode(x.recipe,'hex') AND j.checkpoint->>'expected_stamp' IS NOT DISTINCT FROM x.stamp
                AND j.state IN ('needs_review','dead')''',[payload])

    def association(self, source_id, lock=False):
        return self.store.one('''SELECT s.*,d.environment_namespace,d.resolver_kind,d.canonical_key FROM studio_knowledge.source_associations s
            JOIN studio_knowledge.documents d ON d.id=s.document_id WHERE s.id=%s''' + (' FOR UPDATE OF s' if lock else ''), [source_id])

    def enqueue(self, module, embedding_profile=None):
        rows = self.store.rows('''SELECT s.* FROM studio_knowledge.source_associations s JOIN studio_knowledge.documents d ON d.id=s.document_id
            WHERE s.module_id=%s AND d.environment_namespace=%s AND s.local_index_state='approved' AND s.state IN ('stale','current')''', [module,self.namespace])
        payload=[]
        for source in rows:
            recipe_hash, _ = recipe(decoded(source['scope_manifest']))
            profile_id = embedding_profile['id'] if embedding_profile and source['external_processing_state']=='approved' else None
            key = digest(canonical([str(source['id']),bytes(source['canonical_revision_sha256']).hex(),source['storage_stamp'],recipe_hash.hex(),str(profile_id)]))
            payload.append(dict(key=key.hex(),source_id=str(source['id']),recipe=recipe_hash.hex(),profile_id=str(profile_id) if profile_id else None,
                revision=bytes(source['canonical_revision_sha256']).hex(),checkpoint={'expected_stamp':source['storage_stamp']}))
        self.store.rows('''INSERT INTO studio_knowledge.index_jobs(job_key_sha256,source_association_id,recipe_sha256,profile_id,expected_source_revision,checkpoint)
            SELECT decode(x.key,'hex'),x.source_id,decode(x.recipe,'hex'),x.profile_id,decode(x.revision,'hex'),x.checkpoint
            FROM jsonb_to_recordset(%s::jsonb) x(key text,source_id uuid,recipe text,profile_id uuid,revision text,checkpoint jsonb)
            ON CONFLICT(job_key_sha256) DO UPDATE SET state='queued',attempts=0,next_attempt_at=now()
            WHERE index_jobs.state='complete' AND EXISTS(SELECT 1 FROM studio_knowledge.source_associations s
              WHERE s.id=excluded.source_association_id AND s.state='stale')''',[canonical(payload)])

    def claim(self):
        with self.store.atomic():
            # Exhausted abandoned leases cannot remain running forever.
            self.store.rows('''UPDATE studio_knowledge.index_jobs j SET state='dead',lease_id=NULL,lease_expires_at=NULL,
                last_error_code='attempt_limit' FROM studio_knowledge.source_associations s,studio_knowledge.documents d
                WHERE j.source_association_id=s.id AND s.document_id=d.id AND d.environment_namespace=%s
                AND (%s::text[] IS NULL OR s.module_id=ANY(%s))
                AND j.state='running' AND j.lease_expires_at<now() AND j.attempts>=j.max_attempts''', [self.namespace,self.modules,self.modules])
            return self.store.one('''WITH candidate AS (
                SELECT j.id FROM studio_knowledge.index_jobs j JOIN studio_knowledge.source_associations s ON s.id=j.source_association_id
                JOIN studio_knowledge.documents d ON d.id=s.document_id WHERE d.environment_namespace=%s
                AND (%s::text[] IS NULL OR s.module_id=ANY(%s))
                AND ((j.state IN ('queued','retry') AND j.next_attempt_at<=now()) OR (j.state='running' AND j.lease_expires_at<now()))
                AND j.attempts<j.max_attempts ORDER BY j.next_attempt_at,j.id FOR UPDATE OF j SKIP LOCKED LIMIT 1)
                UPDATE studio_knowledge.index_jobs j SET state='running',attempts=attempts+1,lease_id=%s,
                lease_expires_at=now()+interval '5 minutes',heartbeat_at=now(),updated_at=now()
                FROM candidate WHERE j.id=candidate.id RETURNING j.*''', [self.namespace,self.modules,self.modules,uuid.uuid4()])

    def fence(self, job):
        value = self.store.one('''UPDATE studio_knowledge.index_jobs SET heartbeat_at=now(),lease_expires_at=now()+interval '5 minutes'
            WHERE id=%s AND lease_id=%s AND state='running' AND lease_expires_at>now() RETURNING id''', [job['id'],job['lease_id']])
        if not value:
            raise LeaseLost('lease_lost')

    def current(self, job):
        row = self.association(job['source_association_id'])
        if (not row or row['environment_namespace'] != self.namespace or row['state'] not in ('stale','current')
                or row['local_index_state'] != 'approved' or self.store.revision(row) != bytes(job['expected_source_revision'])
                or bytes(row['canonical_revision_sha256']) != bytes(job['expected_source_revision'])
                or row['storage_stamp'] != decoded(job['checkpoint']).get('expected_stamp')
                or recipe(decoded(row['scope_manifest']))[0] != bytes(job['recipe_sha256'])):
            raise NeedsReview('source_revision_changed')
        return row

    def run_one(self, provider=None):
        job = self.claim()
        if job is None:
            return None
        try:
            self.build(job, provider)
            return 'complete'
        except LeaseLost:
            return 'lease_lost'
        except Exception as error:
            from knowledge_base.jobs import backoff_minutes
            review = isinstance(error, NeedsReview)
            # Exception messages can contain content/paths. Store only controlled codes/types.
            code = str(error) if review else type(error).__name__
            outcome = 'needs_review' if review else 'dead' if job['attempts']>=job['max_attempts'] else 'retry'
            try:
                with self.store.atomic():
                    self.fence(job)
                    self.store.rows('''UPDATE studio_knowledge.index_jobs SET state=%s,lease_id=NULL,lease_expires_at=NULL,
                        last_error_code=%s,next_attempt_at=now()+(%s*interval '1 minute'),updated_at=now()
                        WHERE id=%s AND lease_id=%s''', [outcome,code,backoff_minutes(job['attempts']),job['id'],job['lease_id']])
            except LeaseLost:
                return 'lease_lost'
            return outcome

    def build(self, job, provider):
        source = self.current(job)
        descriptor = self.catalog.lookup(source)
        if descriptor is None:
            raise NeedsReview('canonical_source_missing')
        scope = decoded(source['scope_manifest'])
        recipe_hash, extractor_version = recipe(scope)
        if descriptor['resolver'] == 'curriculum_upload':
            if self.files.stamp(descriptor) != source['storage_stamp']:
                raise NeedsReview('storage_changed')
            # Known version/stamp permits persistent extraction reuse without a byte read.
            existing = self.store.one('''SELECT v.* FROM studio_knowledge.document_versions v
                WHERE v.document_id=%s AND v.storage_stamp=%s ORDER BY v.verified_at DESC LIMIT 1''', [source['document_id'],source['storage_stamp']])
        else:
            existing = None
        raw = None
        if existing:
            raw_hash = bytes(existing['raw_sha256'])
            size = existing['byte_length']
        else:
            raw = self.files.read(descriptor) if descriptor['resolver'] == 'curriculum_upload' else descriptor['value'].encode('utf-8')
            raw_hash, size = digest(raw), len(raw)
        if descriptor['resolver']=='curriculum_upload' and any(value!=raw_hash.hex() for value in descriptor.get('expected',[])):
            raise NeedsReview('checksum_mismatch')
        self.fence(job)
        # Serialize identical extraction identity; text and occurrences commit together.
        with self.store.atomic():
            self.fence(job)
            self.store.rows('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ['studio-extract:' + raw_hash.hex() + recipe_hash.hex()])
            extracted = self.store.one("SELECT * FROM studio_knowledge.extractions WHERE raw_sha256=%s AND recipe_sha256=%s AND state='ready'", [raw_hash,recipe_hash])
            if not extracted:
                if raw is None:
                    raw = self.files.read(descriptor)
                    if digest(raw) != raw_hash:
                        raise NeedsReview('storage_changed')
                occurrences, coverage = extract(raw, descriptor, scope, recipe_hash, lambda: self.fence(job))
                extracted = self.store.one('''INSERT INTO studio_knowledge.extractions(raw_sha256,extractor_version,normalizer_version,
                    chunker_version,recipe_sha256,extracted_text_sha256,state,coverage,completed_at)
                    VALUES(%s,%s,%s,%s,%s,%s,'ready',%s::jsonb,now()) RETURNING *''',
                    [raw_hash,extractor_version,NORMALIZER,CHUNKER,recipe_hash,digest(canonical([o['text_sha256'].hex() for o in occurrences])),canonical(coverage)])
                payload = canonical([dict(o, ordinal=n, text_sha256=o['text_sha256'].hex(),
                    stable_occurrence_sha256=o['stable_occurrence_sha256'].hex()) for n,o in enumerate(occurrences)])
                # Send the potentially large text payload once. This transaction-
                # local value is isolated per connection and cleared at commit.
                self.store.rows("SELECT length(set_config('studio.rag_extraction_batch',%s,true))",[payload])
                # Retain every occurrence, deduplicating only identical text.
                self.store.rows('''INSERT INTO studio_knowledge.chunk_texts(text_sha256,text,tokenizer_version,token_count)
                    SELECT DISTINCT ON (x.text_sha256) decode(x.text_sha256,'hex'),x.text,'cl100k_base/tiktoken-0.14.0',x.token_count
                    FROM jsonb_to_recordset(current_setting('studio.rag_extraction_batch')::jsonb) x(text_sha256 text,text text,token_count integer)
                    ORDER BY x.text_sha256 ON CONFLICT(text_sha256) DO NOTHING''')
                self.store.rows('''INSERT INTO studio_knowledge.chunk_occurrences(extraction_id,chunk_text_id,stable_occurrence_sha256,ordinal,
                    locator_kind,page_start,page_end,section_path,char_start,char_end,printed_label,reference_status)
                    SELECT %s,t.id,decode(x.stable_occurrence_sha256,'hex'),x.ordinal,x.locator_kind,x.page_start,x.page_end,
                    x.section_path,x.char_start,x.char_end,x.printed_label,x.reference_status
                    FROM jsonb_to_recordset(current_setting('studio.rag_extraction_batch')::jsonb) x(text_sha256 text,stable_occurrence_sha256 text,ordinal integer,
                      locator_kind text,page_start integer,page_end integer,section_path text,char_start integer,char_end integer,
                      printed_label text,reference_status text)
                    JOIN studio_knowledge.chunk_texts t ON t.text_sha256=decode(x.text_sha256,'hex')''',[extracted['id']])
            version = self.store.one('''INSERT INTO studio_knowledge.document_versions(document_id,raw_sha256,media_type,byte_length,storage_stamp,source_revision,current_extraction_id)
                VALUES(%s,%s,%s,%s,%s,%s,%s) ON CONFLICT(document_id,raw_sha256)
                DO UPDATE SET current_extraction_id=excluded.current_extraction_id,storage_stamp=excluded.storage_stamp RETURNING id''',
                [source['document_id'],raw_hash,'text/html' if descriptor['resolver']=='inline' else descriptor['key'].rsplit('.',1)[-1],size,
                 source['storage_stamp'],job['expected_source_revision'],extracted['id']])
            self.store.rows("UPDATE studio_knowledge.index_jobs SET stage='embed',document_version_id=%s,checkpoint=checkpoint || %s::jsonb WHERE id=%s AND lease_id=%s",
                [version['id'],canonical({'extraction_id':str(extracted['id'])}),job['id'],job['lease_id']])
        if job['profile_id']:
            embedding_profile = self.store.one('SELECT * FROM studio_knowledge.embedding_profiles WHERE id=%s', [job['profile_id']])
            if bytes(embedding_profile['input_recipe_sha256']) != INPUT_RECIPE or embedding_profile['state']=='retired':
                raise NeedsReview('embedding_profile_mismatch')
            provider = provider or OpenAIEmbeddings(embedding_profile)
            if (provider.provider, provider.model, provider.dims, provider.revision) != tuple(embedding_profile[k] for k in ('provider','model','dimensions','model_revision')):
                raise NeedsReview('embedding_profile_mismatch')
            self.embed(job, extracted['id'], embedding_profile, provider)
        # A storage overwrite during extraction/provider work cannot activate old text.
        if descriptor['resolver'] == 'curriculum_upload' and self.files.stamp(descriptor) != source['storage_stamp']:
            raise NeedsReview('storage_changed')
        with self.store.atomic():
            self.fence(job)
            self.current(job)
            activated = self.store.one('''UPDATE studio_knowledge.source_associations SET current_version_id=%s,current_extraction_id=%s,
                indexed_revision_sha256=%s,state='current',invalidated_at=NULL WHERE id=%s AND canonical_revision_sha256=%s
                AND scope_manifest_sha256=%s AND storage_stamp IS NOT DISTINCT FROM %s AND local_index_state='approved'
                AND canonical_revision_sha256=studio_knowledge.source_revision(module_id,week_id,component_id)
                AND (%s OR external_processing_state='approved') RETURNING id''',
                [version['id'],extracted['id'],job['expected_source_revision'],source['id'],job['expected_source_revision'],
                 source['scope_manifest_sha256'],source['storage_stamp'],job['profile_id'] is None])
            if not activated:
                raise NeedsReview('source_changed_before_activation')
            self.store.rows("UPDATE studio_knowledge.index_jobs SET state='complete',stage='complete',lease_id=NULL,lease_expires_at=NULL,last_error_code=NULL,updated_at=now() WHERE id=%s AND lease_id=%s", [job['id'],job['lease_id']])

    def embed(self, job, extraction_id, embedding_profile, provider):
        # Reused extractions need no provider lock. This read is only a cache
        # fast path: build still verifies current authorization/revision before
        # activating the association, and misses are rechecked under the lock.
        if not self.store.one('''SELECT 1 FROM studio_knowledge.chunk_occurrences o
            WHERE o.extraction_id=%s AND NOT EXISTS(SELECT 1 FROM studio_knowledge.embeddings e
              WHERE e.chunk_text_id=o.chunk_text_id AND e.profile_id=%s) LIMIT 1''',
                [extraction_id,embedding_profile['id']]):
            return
        while True:
            with self.store.atomic():
                self.fence(job)
                current = self.current(job)
                if current['external_processing_state'] != 'approved':
                    raise NeedsReview('external_processing_not_approved')
                # Transaction-scoped locking works with Neon transaction pooling.
                # Recheck cache after lock: concurrent documents cannot double-embed.
                self.store.rows('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ['studio-embed:' + str(embedding_profile['id'])])
                self.fence(job)
                current = self.current(job)
                if current['external_processing_state'] != 'approved':
                    raise NeedsReview('external_processing_not_approved')
                if current['resolver_kind']=='curriculum_upload' and self.files.stamp({'key':current['canonical_key']}) != current['storage_stamp']:
                    raise NeedsReview('storage_changed')
                if not self.store.one("SELECT id FROM studio_knowledge.embedding_profiles WHERE id=%s AND state IN ('candidate','active')",[embedding_profile['id']]):
                    raise NeedsReview('embedding_profile_retired')
                pending = self.store.rows('''SELECT DISTINCT t.id,t.text,t.text_sha256,t.token_count FROM studio_knowledge.chunk_occurrences o
                    JOIN studio_knowledge.chunk_texts t ON t.id=o.chunk_text_id
                    WHERE o.extraction_id=%s AND NOT EXISTS(SELECT 1 FROM studio_knowledge.embeddings e WHERE e.chunk_text_id=t.id AND e.profile_id=%s)
                    ORDER BY t.id LIMIT 64''', [extraction_id,embedding_profile['id']])
                if not pending:
                    return
                vectors, billed = provider.embed([row['text'] for row in pending])
                vectors = validate_vectors(vectors, len(pending), embedding_profile['dimensions'])
                self.fence(job)
                self.store.insert_embeddings(embedding_profile,pending,vectors)
                self.store.rows("UPDATE studio_knowledge.index_jobs SET checkpoint=checkpoint || jsonb_build_object('last_batch_inputs',%s,'last_batch_provider_tokens',%s,'provider_tokens_total',coalesce((checkpoint->>'provider_tokens_total')::bigint,0)+%s),updated_at=now() WHERE id=%s AND lease_id=%s", [len(pending),billed,billed,job['id'],job['lease_id']])
