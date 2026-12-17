"""AI-08 read-only Development inventory; no Django startup or provider calls.

Only aggregate/hash/identity evidence is public. Curriculum stays in memory or
the ignored backend/tmp audit directory. This is an assessment, not an indexer.
"""
import collections
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit, unquote
import zipfile
from concurrent.futures import ThreadPoolExecutor

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = ROOT / 'backend/tmp/hybrid-rag-audit'
OUT = ROOT / 'docs/frontend-features/studio-ai/hybrid-rag'
sys.path[:0] = [str(ROOT / 'backend'), str(ROOT / 'backend/tmp/hybrid-rag-tools')]
HOST = 'ep-odd-grass-ab4t9q2o.eu-west-2.aws.neon.tech'
BRANCH = 'br-raspy-sky-abvs8lq9'
BUCKET = 'lms-staging-files-824892928722'
PROTECTED = re.compile(r'\b(answer\s*key|model\s*answers?|assessment\s*solutions?|correct\s*answers?|marking\s*scheme)\b|^\s*(solutions?|answers?)\s*:?\s*$', re.I | re.M)
KEYS = ('readingContent', 'lessonContent', 'transcript', 'resourceUrl', 'presentationUrl', 'uploadedFileUrl', 'fileUrl', 'sourceFiles', 'files', 'source_content_type', 'sourceContentType', 'contentType', 'weeklyRole', 'pointNumber', 'sectionTitle', 'sectionKind', 'navigationOnly', 'studio')


def sha(value):
    return hashlib.sha256(value if isinstance(value, bytes) else value.encode()).hexdigest()


def env_values():
    values = dict(os.environ)
    for line in (ROOT / 'backend/.env').read_text(encoding='utf-8-sig').splitlines():
        if '=' in line and not line.lstrip().startswith('#'):
            key, value = line.split('=', 1)
            values.setdefault(key.strip(), value.strip().strip('\"').strip("'"))
    return values


def connection():
    import psycopg
    from psycopg.rows import dict_row
    url = urlsplit(env_values()['NEW_ENDPOINT_URL'])
    assert url.hostname in (HOST, HOST.replace('.eu-', '-pooler.eu-')) and url.path == '/neondb'
    conn = psycopg.connect(host=HOST, dbname='neondb', user=unquote(url.username), password=unquote(url.password),
        sslmode='require', connect_timeout=15, autocommit=True, row_factory=dict_row,
        options='-c default_transaction_read_only=on -c statement_timeout=60000 -c lock_timeout=3000')
    check = conn.execute("SELECT current_database() AS db,current_setting('neon.branch_id') AS branch,current_setting('transaction_read_only') AS ro").fetchone()
    assert check == {'db': 'neondb', 'branch': BRANCH, 'ro': 'on'}
    return conn


def metadata():
    from learner_api.studio_ai import sources
    with connection() as conn:
        modules = conn.execute("""SELECT module_catalogue_id AS id,title,source_type,source_id,status
            FROM curriculum.modules WHERE (title ILIKE '%%Risk Management%%' OR title ILIKE '%%Stakeholder%%')
            AND lower(btrim(coalesce(status,'')))<>'inactive' ORDER BY module_catalogue_id""").fetchall()
        ids = [m['id'] for m in modules]
        for m in modules:
            m['family'] = 'Risk' if 'risk' in m.pop('title').lower() else 'Stakeholder'
        weeks = conn.execute("""SELECT id,module_catalogue_id AS module_id,week_number,summary,learning_outcomes
            FROM curriculum.weeks WHERE module_catalogue_id=ANY(%s)
            AND lower(btrim(coalesce(status,'')))<>'inactive' ORDER BY module_catalogue_id,week_number,id""", [ids]).fetchall()
        component_counts = conn.execute("""SELECT c.module_catalogue_id AS module_id,count(*) AS n
            FROM curriculum.components c JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
            WHERE c.module_catalogue_id=ANY(%s) AND lower(btrim(coalesce(c.status,'')))<>'inactive'
            AND lower(btrim(coalesce(w.status,'')))<>'inactive' GROUP BY c.module_catalogue_id""", [ids]).fetchall()
        fields=','.join(f"'{k}',s.value->'{k}'" for k in KEYS)
        rows = conn.execute(f"""SELECT c.id,c.module_catalogue_id AS module_id,c.week_id,c.type,c.title,c.description,
            jsonb_build_object({fields}) AS settings
            FROM curriculum.components c JOIN curriculum.weeks w ON w.id=c.week_id AND w.module_catalogue_id=c.module_catalogue_id
            CROSS JOIN LATERAL (SELECT CASE WHEN jsonb_typeof(c.settings_json->'legacySettings')='string'
                AND pg_input_is_valid(c.settings_json->>'legacySettings','jsonb')
                THEN (c.settings_json->>'legacySettings')::jsonb ELSE c.settings_json->'legacySettings' END AS value) legacy
            CROSS JOIN LATERAL (SELECT CASE WHEN jsonb_typeof(legacy.value)='string' AND pg_input_is_valid(legacy.value#>>'{{}}','jsonb')
                THEN (legacy.value#>>'{{}}')::jsonb ELSE legacy.value END AS value) decoded
            CROSS JOIN LATERAL (SELECT (CASE WHEN jsonb_typeof(decoded.value)='object' THEN decoded.value ELSE '{{}}'::jsonb END)
                ||jsonb_strip_nulls(c.settings_json-'legacySettings') AS value) s
            WHERE c.module_catalogue_id=ANY(%s) AND lower(btrim(coalesce(c.status,'')))<>'inactive'
            AND lower(btrim(coalesce(w.status,'')))<>'inactive'
            AND c.type=ANY(%s)
            AND c.title !~* '\\m(quiz|assignment|exam|solutions?|answer[[:space:]]*key|model[[:space:]]*answers?|marking|rubric|assessment[[:space:]]+(task|brief|solutions?))\\M'
            AND concat_ws(' ',s.value->>'source_content_type',s.value->>'sourceContentType',s.value->>'contentType',s.value->>'weeklyRole') !~* '(quiz|assessment|assignment|exam|solution|answer.key|model.answer|marking|rubric)'
            ORDER BY c.module_catalogue_id,c.week_id,c.id""", [ids,list(sources.SAFE_TYPES)]).fetchall()
        # Never persist assessment bodies or non-allowlisted settings.
        counts = collections.defaultdict(collections.Counter)
        for count in component_counts:counts[count['module_id']]['all_components']=count['n']
        safe = []
        for row in rows:
            s = sources.normalized_settings(row['settings'])
            if row['type'] not in sources.SAFE_TYPES or sources.protected(row['title'], s):
                counts[row['module_id']]['excluded_type_or_protected'] += 1
                continue
            if s.get('navigationOnly') is True or (isinstance(s.get('studio'), dict) and s['studio'].get('navigationOnly') is True):
                counts[row['module_id']]['excluded_navigation'] += 1
                continue
            row['settings'] = {k:s[k] for k in KEYS if k in s}
            safe.append(row)
        for mid,count in counts.items():
            count['excluded_type_or_protected']=count['all_components']-sum(r['module_id']==mid for r in safe)-count['excluded_navigation']
        points = conn.execute('SELECT week_id,module_id,points_json,revision FROM curriculum.web_week_points WHERE module_id=ANY(%s)', [ids]).fetchall()
        schema = conn.execute("""SELECT table_schema,table_name,column_name,udt_name,is_nullable
            FROM information_schema.columns WHERE table_schema='knowledge'
            OR (table_schema='curriculum' AND table_name IN ('modules','weeks','components','web_week_points')) ORDER BY 1,2,ordinal_position""").fetchall()
        indexes = conn.execute("SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='knowledge' ORDER BY 1,2").fetchall()
        knowledge = {}
        for table in ('books','book_versions','pages','sections','chunks','embeddings','chunk_vectors','curriculum_links','ingestion_jobs'):
            knowledge[table] = conn.execute(f'SELECT count(*) AS n FROM knowledge.{table}').fetchone()['n']
        knowledge['spaces'] = conn.execute('SELECT provider,model,dims,status FROM knowledge.embedding_spaces').fetchall()
        knowledge['sizes'] = conn.execute("SELECT relname,pg_total_relation_size(relid) AS total_bytes FROM pg_stat_user_tables WHERE schemaname='knowledge' ORDER BY relname").fetchall()
        knowledge['chunk_sizes'] = conn.execute('SELECT count(*) AS n,sum(octet_length(content)) AS text_bytes,sum(pg_column_size(tsv)) AS tsv_bytes,sum(token_count) AS recorded_tokens FROM knowledge.chunks').fetchone()
        knowledge['fts_index_bytes'] = conn.execute("SELECT pg_relation_size('knowledge.chunks_tsv') AS n").fetchone()['n']
        evidence = dict(branch=BRANCH,database='neondb',read_only=True,modules=modules,counts=counts,schema=schema,indexes=indexes,knowledge=knowledge)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT/'database-evidence.json').write_text(json.dumps(evidence,indent=2,default=str),encoding='utf-8')
        PRIVATE.mkdir(parents=True,exist_ok=True)
        (PRIVATE/'eligible-source-input.json').write_text(json.dumps(dict(modules=modules,weeks=weeks,rows=safe,points=points,counts=counts),default=str),encoding='utf-8')
        print(json.dumps({'modules':len(modules),'weeks':len(weeks),'eligible_components':len(safe),'excluded_components':sum(c['all_components'] for c in counts.values())-len(safe),'knowledge':knowledge}),flush=True)


def configure_storage():
    from django.conf import settings
    v=env_values()
    assert v.get('STORAGE_BACKEND')=='s3' and v.get('AWS_S3_STORAGE_BUCKET')==BUCKET
    assert urlsplit(v.get('AWS_S3_STORAGE_ENDPOINT_URL','')).hostname in (None,'s3.eu-west-2.amazonaws.com')
    for key in ('AWS_PROFILE','AWS_DEFAULT_REGION','AWS_ACCESS_KEY_ID','AWS_SECRET_ACCESS_KEY','AWS_SESSION_TOKEN'):
        if key in v: os.environ.setdefault(key,v[key])
    settings.configure(SECRET_KEY='read-only-audit',DATABASES={'default':{'ENGINE':'django.db.backends.dummy'}},
        MEDIA_ROOT=str(ROOT/'backend/media'),STORAGE_BACKEND='s3',AWS_S3_STORAGE_BUCKET=BUCKET,
        AWS_S3_STORAGE_REGION='eu-west-2',AWS_S3_STORAGE_ENDPOINT_URL=v.get('AWS_S3_STORAGE_ENDPOINT_URL',''),
        AZURE_STORAGE_ACCOUNT=v.get('AZURE_STORAGE_ACCOUNT',''),AZURE_STORAGE_KEY='',
        AZURE_CURRICULUM_CONTAINER=v.get('AZURE_CURRICULUM_CONTAINER','curriculum-uploads'))
    logging.disable(logging.CRITICAL)


def inventory():
    configure_storage()
    from learner_api.studio_ai import sources
    from learner_api.reading_document_identity import embedded_curriculum_pdf_path, verified_pdf_version, _embedded_pdf_version
    from curriculum_api import upload_storage
    from curriculum_api.catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT
    from knowledge_base.extract import open_pdf, extract_page
    from html.parser import HTMLParser
    from types import FunctionType, SimpleNamespace
    import tiktoken
    enc=tiktoken.get_encoding('cl100k_base')
    data=json.loads((PRIVATE/'eligible-source-input.json').read_text(encoding='utf-8'))
    counts={m['id']:collections.Counter(data['counts'].get(m['id'],{})) for m in data['modules']}
    refs=[]; documents={}; text_cache={}; records=[]; byhash={}

    def plain(value):
        if not isinstance(value,str): return ''
        parser=sources.TextOnly();parser.feed(value)
        return '\n'.join(' '.join(x.split()) for x in ''.join(parser.parts).splitlines() if x.strip())

    def file_text(value):
        return '\n'.join(' '.join(x.split()) for x in value.splitlines() if x.strip())

    def text_record(text):
        key=sha(text)
        if key in text_cache: return text_cache[key]
        toks=enc.encode(text,disallowed_special=())
        chunks=[]
        start=0
        while start<len(toks):
            end=min(start+600,len(toks))
            # Do not corrupt a multibyte code point at a token cut.
            while end<len(toks):
                try: enc.decode_bytes(toks[start:end]).decode('utf-8');break
                except UnicodeDecodeError: end+=1
            value=enc.decode_bytes(toks[start:end]).decode('utf-8')
            chunks.append({'hash':sha(value),'tokens':len(enc.encode(value,disallowed_special=())),'bytes':len(value.encode())})
            if end==len(toks):break
            next_start=end-90
            while next_start<end:
                try: enc.decode_bytes(toks[next_start:end]).decode('utf-8');break
                except UnicodeDecodeError: next_start+=1
            start=next_start
        value={'hash':key,'tokens':len(toks),'bytes':len(text.encode()),'chunks':chunks}
        text_cache[key]=value
        return value

    def add(mid,wid,cid,kind,text,locator):
        text=file_text(text) if kind in ('pdf_page','pptx_slide') else plain(text)
        if not text:return
        if PROTECTED.search(text):
            counts[mid]['excluded_protected_sections']+=1;return
        if re.search(r'\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b',text):
            counts[mid]['quarantined_contact_sections']+=1;return
        record=text_record(text)
        refs.append({'module_id':mid,'week_id':wid,'component_id':cid,'kind':kind,'locator':locator,'text_hash':record['hash']})
        counts[mid][kind]+=1

    class Links(HTMLParser):
        def __init__(self,value):
            super().__init__();self.urls=[];self.embeds=[];self.feed(value or '')
        def handle_starttag(self,tag,attrs):
            a=dict(attrs)
            if tag in ('iframe','embed','object','a'):
                u=a.get('data' if tag=='object' else 'href' if tag=='a' else 'src','')
                if u:self.urls.append(u)
                if tag in ('iframe','embed','object'):self.embeds.append(u)

    for w in data['weeks']:
        mid=w['module_id'];counts[mid]['weeks']+=1
        add(mid,w['id'],None,'weekly_introduction',w['summary'],'summary')
        outcomes=w['learning_outcomes']
        if isinstance(outcomes,list):
            outcomes='\n'.join(x if isinstance(x,str) else str(x.get('text') or x.get('description') or x.get('title') or '') for x in outcomes)
        add(mid,w['id'],None,'learning_outcomes',outcomes,'learning_outcomes')
    for row in data['points']:
        points=json.loads(row['points_json'])
        counts[row['module_id']]['authored_point_names']+=len(points)
        allowed={r['id'] for r in data['rows'] if r['module_id']==row['module_id'] and r['week_id']==row['week_id']}
        for point in points:
            if sources.protected(point.get('title'),{}) or not allowed.intersection(point.get('componentIds') or []):
                counts[row['module_id']]['excluded_point_names']+=1;continue
            add(row['module_id'],row['week_id'],None,'point_name',point.get('title'),'point:'+point['id'])
    for row in data['rows']:
        mid,wid,cid,s=row['module_id'],row['week_id'],row['id'],row['settings']
        counts[mid]['eligible_components']+=1;counts[mid]['type_'+row['type']]+=1
        role=' '.join(str(s.get(k) or '') for k in ('source_content_type','sourceContentType','weeklyRole'))
        label=(row['title']+' '+role).lower()
        category='book_chapter' if re.search(r'chapter|book.?reading|book chapter',label) else 'extended_reading' if re.search(r'extended|source.?reading|source.?read',label) else 'authored_reading'
        if row['type']=='reading':counts[mid]['reading_category_'+category]+=1
        if re.search(r'case.?stud',label):counts[mid]['educational_case_study_candidates']+=1
        add(mid,wid,cid,'point_or_component_description',row.get('description'),'description')
        add(mid,wid,cid,category,s.get('readingContent'),'readingContent')
        add(mid,wid,cid,'video_lesson_text' if row['type']=='video' else 'lesson_text',s.get('lessonContent'),'lessonContent')
        add(mid,wid,cid,'video_transcript' if row['type']=='video' else 'podcast_transcript' if row['type'] in ('audio','podcast') else 'other_transcript',s.get('transcript'),'transcript')
        links=Links('\n'.join(str(s.get(k) or '') for k in sources.TEXT_KEYS))
        urls=list(links.urls)+[s[k] for k in sources.RESOURCE_KEYS if isinstance(s.get(k),str)]
        for field in ('sourceFiles','files'):
            if isinstance(s.get(field),list): urls.extend(x.get('url','') for x in s[field] if isinstance(x,dict))
        paths=set();external=set()
        for url in urls:
            path=embedded_curriculum_pdf_path(url)
            if not path:
                local=sources.upload_path(url)
                path=f'{COMPONENT_UPLOAD_ROOT}/{local}' if local else None
            if path:paths.add(path)
            elif re.search(r'\.(pdf|pptx?|docx?|srt|vtt)(?:[?#]|$)',url,re.I):external.add(sha(url))
        counts[mid]['external_or_unsupported_file_references']+=len(external)
        for path in sorted(paths):
            docs=documents.setdefault(path,{'associations':[]})
            docs['associations'].append({'module_id':mid,'week_id':wid,'component_id':cid,'kind':category if row['type']=='reading' else row['type']})
            counts[mid]['document_references']+=1
        row['_paths']=sorted(paths)
    print(json.dumps({'stage':'sources','text_references':len(refs),'storage_paths':len(documents)}),flush=True)
    file_cache=PRIVATE/'files';file_cache.mkdir(parents=True,exist_ok=True)
    cached_meta=PRIVATE/'file-metadata.json'
    previous=json.loads(cached_meta.read_text()) if cached_meta.exists() else {}
    class TextPage:
        """Same extractor output without unused image bytes in text dictionaries."""
        def __init__(self,page):self.page=page
        def __getattr__(self,key):return getattr(self.page,key)
        def get_text(self,kind):
            import fitz
            return self.page.get_text(kind,flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
    def read_document(path):
        started=time.perf_counter()
        try:
            old=previous.get(sha(path),{})
            if ('--offline-replay' in sys.argv or ('--resume' in sys.argv and old.get('status')=='verified')) and old.get('sha256'):
                saved=file_cache/(old['sha256']+'.'+path.rsplit('.',1)[-1].lower())
                if saved.exists():
                    raw=saved.read_bytes()
                    if len(raw)==old['size'] and sha(raw)==old['sha256']:
                        return ('verified',raw,old['size'],'',old.get('read_ms',0))
            if '--offline-replay' in sys.argv:
                return (old.get('status','unavailable_in_local_snapshot'),None,old.get('size',0),'',0)
            opened=upload_storage.open_stream(path,length=100*1024*1024+1)
            if opened is None:return ('missing',None,0,'',0)
            stream,size,mime=opened
            try:
                if size>100*1024*1024:return ('audit_size_limit',None,size,mime,0)
                raw=b''.join(stream)
            finally:
                if hasattr(stream,'close'):stream.close()
            return ('verified' if len(raw)==size else 'incomplete',raw,size,mime,round((time.perf_counter()-started)*1000,2))
        except Exception as error:return (type(error).__name__,None,0,'',0)
    pool=ThreadPoolExecutor(max_workers=6)
    downloads=pool.map(read_document,documents,buffersize=6)
    for index,((path,result),download) in enumerate(zip(documents.items(),downloads),1):
        start=time.perf_counter();path_hash=sha(path);extension=path.rsplit('.',1)[-1].lower()
        result['format']=extension
        try:
            # Resume/replay proves cached byte identity, not that a mutable
            # storage path still has those bytes. This is a bounded snapshot.
            status,raw,size,mime,read_ms=download
            if status!='verified':
                result['status']=status
                if size:result['reported_byte_length']=size
                continue
            if extension=='pdf' and not raw.startswith(b'%PDF-'):result['status']='invalid_header';continue
            digest=sha(raw)
            result.update(status='verified',sha256=digest,size=size,format=extension)
            old_observed=previous.get(path_hash,{}).get('observed_at')
            cached_snapshot='--offline-replay' in sys.argv or ('--resume' in sys.argv and previous.get(path_hash,{}).get('status')=='verified')
            result['observed_at']=old_observed if cached_snapshot else datetime.now(timezone.utc).isoformat()
            result['local_verified_at']=datetime.now(timezone.utc).isoformat()
            file_path=file_cache/(digest+'.'+extension)
            if not file_path.exists():file_path.write_bytes(raw)
            result['read_ms']=read_ms
            expected=[]
            for assoc in result['associations']:
                source=next(r for r in data['rows'] if r['id']==assoc['component_id'])
                for item in source['settings'].get('sourceFiles') or []:
                    if not isinstance(item,dict):continue
                    basename=unquote(urlsplit(item.get('url') or '').path).rsplit('/',1)[-1]
                    if basename and (path.rsplit('/',1)[-1]==basename or path.endswith('-'+basename)) and item.get('sha256'):
                        expected.append(item['sha256'])
                if path in [embedded_curriculum_pdf_path(u) for u in Links(source['settings'].get('readingContent','')).embeds]:
                    reading={'contentHtml':source['settings'].get('readingContent',''),'resourceUrl':source['settings'].get('resourceUrl'),
                        'notebookSourceFiles':source['settings'].get('sourceFiles')}
                    # Execute the existing resolver code against these already
                    # verified bytes without replacing the shared storage module
                    # used by concurrent GETs.
                    isolated=dict(verified_pdf_version.__globals__)
                    isolated['upload_storage']=SimpleNamespace(UPLOAD_URL_PREFIX=upload_storage.UPLOAD_URL_PREFIX,
                        UploadStorageReadError=upload_storage.UploadStorageReadError,
                        open_stream=lambda _: (iter([raw]),size,mime))
                    isolated['_embedded_pdf_version']=FunctionType(_embedded_pdf_version.__code__,isolated,argdefs=_embedded_pdf_version.__defaults__)
                    resolver=FunctionType(verified_pdf_version.__code__,isolated,argdefs=verified_pdf_version.__defaults__)
                    selector=upload_storage.UPLOAD_URL_PREFIX+path.split('/',1)[1]
                    assoc['verified_notebook_version']=resolver(reading,selector)
            result['associated_checksum_count']=len(expected)
            result['expected_sha256']=sorted(set(expected))
            if any(x!=digest for x in expected):result['status']='checksum_mismatch';continue
            if digest not in byhash:
                extraction=time.perf_counter();sections=[];page_status=collections.Counter()
                if extension=='pdf':
                    with open_pdf(raw) as pdf:
                        for n in range(len(pdf)):
                            page=extract_page(TextPage(pdf[n]),n+1);page_status[page.status]+=1
                            if page.status=='text':sections.append((f'pdf:{n+1}',page.text))
                else:
                    from pptx import Presentation
                    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                        assert sum(x.file_size for x in archive.infolist())<=200*1024*1024 and len(archive.infolist())<=10000
                    slides=Presentation(io.BytesIO(raw)).slides
                    for n,slide in enumerate(slides,1):
                        text='\n'.join(shape.text for shape in slide.shapes if shape.has_text_frame)
                        page_status['text' if text.strip() else 'no_text']+=1
                        if text.strip():sections.append((f'slide:{n}',text))
                byhash[digest]={'sections':sections,'page_status':dict(page_status),'extraction_ms':round((time.perf_counter()-extraction)*1000,2),
                    'text_hash':sha('\n\n'.join(file_text(text) for _,text in sections))}
            extracted=byhash[digest]
            result.update({k:v for k,v in extracted.items() if k!='sections'})
            for assoc in result['associations']:
                for locator,text in extracted['sections']:
                    add(assoc['module_id'],assoc['week_id'],assoc['component_id'],'pdf_page' if extension=='pdf' else 'pptx_slide',text,locator+':'+digest)
        except Exception as error:
            result.update(status='blocked',error_type=type(error).__name__)
        finally:
            previous[path_hash]={k:v for k,v in result.items() if k!='associations'}
            cached_meta.write_text(json.dumps(previous),encoding='utf-8')
            if index%20==0 or index==len(documents):
                print(json.dumps({'stage':'documents','done':index,'total':len(documents),'states':dict(collections.Counter(v['status'] for v in previous.values()))}),flush=True)
    pool.shutdown()
    def totals(selected):
        hashes={r['text_hash'] for r in selected}
        unique=[text_cache[h] for h in hashes]
        chunks=[c for t in unique for c in t['chunks']]
        unique_chunks={c['hash']:c for c in chunks}
        all_chunks=[c for r in selected for c in text_cache[r['text_hash']]['chunks']]
        return dict(source_section_references=len(selected),unique_text_sections=len(hashes),
            tokens_before_dedup=sum(text_cache[r['text_hash']]['tokens'] for r in selected),
            tokens_unique_text=sum(t['tokens'] for t in unique),text_bytes_unique=sum(t['bytes'] for t in unique),
            chunks_before_dedup=len(all_chunks),chunks_after_text_dedup=len(chunks),unique_chunks=len(unique_chunks),
            duplicate_chunk_occurrences=len(all_chunks)-len(unique_chunks),duplicate_chunks_within_unique_text=len(chunks)-len(unique_chunks),
            chunk_tokens_before_dedup=sum(c['tokens'] for c in all_chunks),chunk_tokens_after_text_dedup=sum(c['tokens'] for c in chunks),
            embedding_input_tokens=sum(c['tokens'] for c in unique_chunks.values()),chunk_bytes_unique=sum(c['bytes'] for c in unique_chunks.values()))
    module_results=[]
    for module in data['modules']:
        mid=module['id'];relevant=[d for d in documents.values() if any(a['module_id']==mid for a in d['associations'])]
        formats={}
        for extension in ('pdf','pptx'):
            group=[d for d in relevant if d.get('format')==extension]
            verified=[d for d in group if d.get('status')=='verified']
            formats[extension]={'source_associations':sum(sum(a['module_id']==mid for a in d['associations']) for d in group),
                'storage_paths':len(group),'verified_paths':len(verified),
                'unique_verified_hashes':len({d['sha256'] for d in verified}),
                'withheld_paths':len(group)-len(verified)}
        module_results.append({**module,'counts':dict(counts[mid]),'tokens':totals([r for r in refs if r['module_id']==mid]),
            'unique_verified_documents':len({d['sha256'] for d in relevant if d.get('status')=='verified'}),
            'document_states':dict(collections.Counter(d['status'] for d in relevant)),
            'document_formats':formats})
    evidence=dict(method={'tokenizer':'tiktoken '+tiktoken.__version__,'encoding':'cl100k_base','target_tokens':600,'overlap_tokens':90,
        'completed_at':datetime.now(timezone.utc).isoformat(),'offline_replay':'--offline-replay' in sys.argv,
        'normalization':'HTML visible text for authored fields; literal file text; per-line whitespace collapsed; preserve case and line boundaries','scope':'all visible matching module records; no learner records'},
        modules=module_results,totals=totals(refs),documents={sha(k):v for k,v in documents.items()},
        document_summary={'references':sum(len(d['associations']) for d in documents.values()),'storage_paths':len(documents),
            'states':dict(collections.Counter(d['status'] for d in documents.values())),
            'unique_byte_hashes':len(byhash),'unique_document_text_hashes':len({d['text_hash'] for d in byhash.values() if d['sections']}),
            'documents_with_text':sum(bool(d['sections']) for d in byhash.values()),
            'documents_without_text':sum(not d['sections'] for d in byhash.values()),
            'unique_file_bytes':sum(next(v['size'] for v in documents.values() if v.get('sha256')==h) for h in byhash),
            'unique_page_status':dict(sum((collections.Counter(v['page_status']) for v in byhash.values()),collections.Counter()))},
        inline_only=totals([r for r in refs if r['kind'] not in ('pdf_page','pptx_slide')]),
        files_only=totals([r for r in refs if r['kind'] in ('pdf_page','pptx_slide')]))
    (OUT/'inventory-evidence.json').write_text(json.dumps(evidence,indent=2),encoding='utf-8')
    (OUT/'source-associations.json').write_text(json.dumps(refs,indent=2),encoding='utf-8')
    (OUT/'text-hash-manifest.json').write_text(json.dumps(text_cache,indent=2),encoding='utf-8')
    print(json.dumps({'totals':evidence['totals'],'documents':evidence['document_summary']}),flush=True)


if __name__=='__main__':
    try:
        if '--offline-replay' in sys.argv:
            import socket
            from unittest.mock import patch
            with patch.object(socket.socket,'connect',side_effect=RuntimeError('Network disabled in offline audit replay')):
                inventory()
        else:
            (metadata if '--metadata' in sys.argv else inventory)()
    except Exception as error:
        print(json.dumps({'failed':type(error).__name__}),flush=True)
        raise SystemExit(1)
