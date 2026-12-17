"""Read-only Dev curriculum storage audit. No Django app startup or DB access.

Uses the existing upload reader, guarded to the reviewed staging bucket. Does
not fetch authored hosts, create containers, sign URLs, or write remote data.
"""
import hashlib
import json
import os
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
values = dict(os.environ)
for line in (ROOT / 'backend/.env').read_text(encoding='utf-8').splitlines():
    if '=' in line and not line.lstrip().startswith('#'):
        key, value = line.split('=', 1)
        values.setdefault(key.strip(), value.strip().strip('\"').strip("'"))
if values.get('STORAGE_BACKEND') != 's3' or values.get('AWS_S3_STORAGE_BUCKET') != 'lms-staging-files-824892928722':
    raise SystemExit('Refused: effective storage is not the reviewed Development staging bucket.')
# Match the application's environment loader for the existing credential chain.
# Credentials remain inside the process and are never included in evidence.
for key in ('AWS_PROFILE', 'AWS_DEFAULT_REGION', 'AWS_ACCESS_KEY_ID', 'AWS_SECRET_ACCESS_KEY', 'AWS_SESSION_TOKEN'):
    if key in values:
        os.environ.setdefault(key, values[key])
from django.conf import settings
settings.configure(
    SECRET_KEY='local-read-only-storage-audit',
    DATABASES={'default': {'ENGINE': 'django.db.backends.dummy'}},
    MEDIA_ROOT=str(ROOT / 'backend/media'),
    STORAGE_BACKEND='s3',
    AWS_S3_STORAGE_BUCKET=values['AWS_S3_STORAGE_BUCKET'],
    AWS_S3_STORAGE_REGION=values.get('AWS_S3_STORAGE_REGION', 'eu-west-2'),
    AWS_S3_STORAGE_ENDPOINT_URL=values.get('AWS_S3_STORAGE_ENDPOINT_URL', ''),
    AZURE_STORAGE_ACCOUNT=values.get('AZURE_STORAGE_ACCOUNT', ''),
    AZURE_STORAGE_KEY='',
    AZURE_CURRICULUM_CONTAINER=values.get('AZURE_CURRICULUM_CONTAINER', 'curriculum-uploads'),
)
from curriculum_api import upload_storage
from learner_api.reading_document_identity import embedded_curriculum_pdf_path, verified_pdf_version
from unittest.mock import patch


class Embeds(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.urls = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag in {'iframe', 'embed', 'object'}:
            self.urls.append(dict(attrs).get('data' if tag == 'object' else 'src', ''))


folder = ROOT / 'docs/frontend-features/studio-embedded-pdf'
rows = json.loads((folder / 'dev-audit.json').read_text(encoding='utf-8'))['rows']
metadata = json.loads((folder / 'notebook-metadata.json').read_text(encoding='utf-8'))
def html_values(value):
    if isinstance(value, dict):
        return [html for key, item in value.items() if key != 'legacySettings' for html in html_values(item)]
    if isinstance(value, list):
        return [html for item in value for html in html_values(item)]
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (ValueError, TypeError):
            return [value] if '<' in value else []
        return html_values(decoded) if not isinstance(decoded, str) else [decoded]
    return []

for assignment in json.loads((folder / 'assignment-audit.json').read_text(encoding='utf-8'))['rows']:
    rows.append({**assignment, 'content_html': '\n'.join(html_values(assignment['settings_json'])),
                 'resource_url': '', 'source_files': None})
objects = {}
for row in rows:
    for url in Embeds(row['content_html'] or '').urls:
        path = embedded_curriculum_pdf_path(url)
        if path:
            components = objects.setdefault(path, {'components': []})['components']
            if row['id'] not in components:
                components.append(row['id'])
print(json.dumps({'backend': 's3', 'bucket': settings.AWS_S3_STORAGE_BUCKET,
                  'container': settings.AZURE_CURRICULUM_CONTAINER, 'objects': len(objects)}), flush=True)
for path, result in objects.items():
    try:
        opened = upload_storage.open_stream(path)
        if opened is None:
            result['status'] = 'missing'
        else:
            chunks, size, mime = opened
            data = b''.join(chunks)
            result.update(size=size, bytes_read=len(data), sha256=hashlib.sha256(data).hexdigest(),
                          pdf_header=data.startswith(b'%PDF-'), status='verified' if len(data) == size and data.startswith(b'%PDF-') else 'invalid')
            if result['status'] == 'verified':
                import fitz
                with fitz.open(stream=data, filetype='pdf') as pdf:
                    result['pages'] = len(pdf)
                result['notebook_versions'] = {}
                for row in rows:
                    if row['id'] in result['components']:
                        reading = {'contentHtml': row['content_html'], 'resourceUrl': row['resource_url'],
                                   'notebookSourceFiles': row['source_files'] or metadata.get(row['id'], {}).get('sourceFiles')}
                        with patch.object(upload_storage, 'open_stream', return_value=(iter([data]), len(data), mime)):
                            url = upload_storage.UPLOAD_URL_PREFIX + path.split('/', 1)[1]
                            result['notebook_versions'][row['id']] = verified_pdf_version(reading, url)
                private = ROOT / 'frontend/.local/studio-embedded-pdf'
                private.mkdir(parents=True, exist_ok=True)
                (private / (result['sha256'] + '.pdf')).write_bytes(data)
                # Private local evidence only; not added to version control.
                if 'COMP-M01-W13-EXTENDED-SHARED-READING/' in path:
                    private = ROOT / 'frontend/.local/studio-embedded-pdf'
                    private.mkdir(parents=True, exist_ok=True)
                    (private / 'week13.pdf').write_bytes(data)
    except Exception as error:
        result.update(status='blocked', error_type=type(error).__name__,
                      cause_type=type(error.__cause__).__name__ if error.__cause__ else None)
    print(json.dumps({'path': path, **result}), flush=True)
    (folder / 'expanded-storage-audit.json').write_text(json.dumps(objects, indent=2), encoding='utf-8')
raise SystemExit(any(result.get('status') != 'verified' for result in objects.values()))
