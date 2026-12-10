"""Move every module and Free Course cover into object storage as WebP.

Covers in the database point at three kinds of place:

* the college's WordPress uploads (``https://kentbusinesscollege.org/wp-content/...``):
  full-size PNGs of ~1.9 MB, downloaded whole by every catalogue card;
* Azure (``https://<account>.blob.core.windows.net/course-cover-images/...?<SAS>``),
  read by the browser straight from Azure even in S3 mode;
* an older upload of ours (``/curriculum_api/curriculum/uploads/...``).

Each distinct source is read once, put through ``image_assets`` (validated,
re-encoded as WebP at 400/800/1600 px, content-addressed, immutable cache
header) and every row that used it is pointed at the new 800 px URL.

Safety
------
* Dry run by default: reads and converts, writes nothing to storage or DB.
* ``--apply`` requires ``--manifest``: table, id, old URL and new URL of every
  row, written before the first update, is the rollback (set each row's
  ``cover_image_url`` back to ``old_url``).
* Rows are updated ``where <id> = %s and cover_image_url = <old url>``, so a
  cover somebody changed meanwhile is left alone.
* Web sources are fetched only from ``--allow-host`` hosts (default: the
  college site and Azure blob hosts), over https, with a size cap.
* A source that cannot be read or is not an image leaves its rows untouched
  and is listed at the end.
* The original files (WordPress, Azure) are never modified or deleted.

    python manage.py move_cover_images_to_storage                 # dry run
    python manage.py move_cover_images_to_storage --apply --manifest covers.json
"""
from __future__ import annotations

import json
import urllib.request
from urllib.parse import unquote, urlsplit

from django.core.management.base import BaseCommand, CommandError
from django.db import connection

from ...catalogue.infrastructure import upload_storage
from ...catalogue.infrastructure import image_assets

TABLES = (
    ('curriculum.modules', 'module_catalogue_id'),
    ('curriculum.free_courses', 'id'),
)
DEFAULT_HOSTS = ('kentbusinesscollege.org', '.blob.core.windows.net')
FETCH_TIMEOUT_SECONDS = 30


class SourceUnavailable(Exception):
    pass


class Command(BaseCommand):
    help = 'Re-store module and Free Course covers as content-addressed WebP in object storage.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Store the images and update the rows.')
        parser.add_argument('--manifest', help='Where to write the rollback manifest (required with --apply).')
        parser.add_argument('--table', choices=[t for t, _ in TABLES], help='Only this table.')
        parser.add_argument('--limit', type=int, default=0, help='Only the first N distinct sources.')
        parser.add_argument(
            '--allow-host', action='append', default=[],
            help='Extra host (or ".suffix") a web source may come from. Repeatable.',
        )
        parser.add_argument(
            '--allow-local-storage', action='store_true',
            help='Allow --apply when object storage is not configured (developer machine only).',
        )

    # -- reading -----------------------------------------------------------
    def rows(self, only_table):
        found = []
        for table, key in TABLES:
            if only_table and table != only_table:
                continue
            with connection.cursor() as cursor:
                cursor.execute(
                    f"""select {key}, cover_image_url from {table}
                         where coalesce(cover_image_url, '') <> ''
                           and cover_image_url not like 'data:%%'
                         order by {key}"""
                )
                for identifier, url in cursor.fetchall():
                    if not image_assets.is_stored_cover(url):
                        found.append({'table': table, 'key': key, 'id': identifier, 'url': url})
        return found

    def host_allowed(self, host):
        host = (host or '').lower()
        for allowed in self.hosts:
            allowed = allowed.lower()
            if allowed.startswith('.') and host.endswith(allowed):
                return True
            if host == allowed or host == f'www.{allowed}':
                return True
        return False

    def read_source(self, url):
        relative = self.upload_path(url)
        if relative:
            try:
                opened = upload_storage.open_stream(relative)
            except upload_storage.UploadStorageReadError as error:
                raise SourceUnavailable(f'storage read failed ({type(error).__name__})') from error
            if opened is None:
                raise SourceUnavailable('upload not found')
            stream, total, _type = opened
            if total > image_assets.MAX_SOURCE_BYTES:
                raise SourceUnavailable('larger than 20 MB')
            return b''.join(stream)
        parts = urlsplit(url)
        if parts.scheme != 'https' or not self.host_allowed(parts.hostname):
            raise SourceUnavailable(f'host not allowed ({parts.hostname or parts.scheme})')
        if (parts.hostname or '').endswith('.blob.core.windows.net'):
            stored = self.read_blob(parts)
            if stored is not None:
                return stored
        request = urllib.request.Request(url, headers={'User-Agent': 'lms-cover-migration/1.0'})
        try:
            with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
                raw = response.read(image_assets.MAX_SOURCE_BYTES + 1)
        except Exception as error:  # noqa: BLE001 - reported per source
            raise SourceUnavailable(f'download failed ({type(error).__name__}: {error})') from error
        if len(raw) > image_assets.MAX_SOURCE_BYTES:
            raise SourceUnavailable('larger than 20 MB')
        return raw

    @staticmethod
    def upload_path(url):
        path = urlsplit(str(url)).path
        marker = upload_storage.UPLOAD_URL_PREFIX
        if marker not in path:
            return None
        tail = unquote(path.split(marker, 1)[1]).strip('/')
        if not tail or '..' in tail.split('/'):
            return None
        from ...catalogue.infrastructure.upload_paths import COMPONENT_UPLOAD_ROOT
        return f'{COMPONENT_UPLOAD_ROOT}/{tail}'

    @staticmethod
    def read_blob(parts):
        """The blob through the configured storage client (the S3 mirror in S3
        mode), or None to fall back to the stored (SAS) URL."""
        from learner_api import evidence_storage
        segments = unquote(parts.path).strip('/').split('/', 1)
        if len(segments) != 2 or not evidence_storage.azure_configured():
            return None
        try:
            client = evidence_storage._service_client().get_blob_client(segments[0], segments[1])
            return client.download_blob().readall()
        except Exception:  # noqa: BLE001 - the SAS URL is tried next
            return None

    # -- run ---------------------------------------------------------------
    def handle(self, *args, **options):
        apply = options['apply']
        if apply and not options['manifest']:
            raise CommandError('--apply needs --manifest: it is the rollback.')
        if apply and not upload_storage.azure_enabled() and not options['allow_local_storage']:
            raise CommandError(
                'Object storage is not configured, so covers would land on this machine\'s disk only. '
                'Configure STORAGE_BACKEND=s3 (or Azure), or pass --allow-local-storage on a developer machine.'
            )
        self.hosts = list(DEFAULT_HOSTS) + list(options['allow_host'])
        rows = self.rows(options['table'])
        by_url = {}
        for row in rows:
            by_url.setdefault(row['url'], []).append(row)
        sources = list(by_url.items())
        if options['limit']:
            sources = sources[:options['limit']]
        self.stdout.write(
            f'{len(rows)} row(s) use {len(by_url)} distinct cover source(s); '
            f'{"converting and storing" if apply else "dry run over"} {len(sources)}.'
        )

        converted, failed = {}, []
        source_bytes = webp_bytes = 0
        for url, used_by in sources:
            label = url if len(url) < 110 else url[:107] + '...'
            try:
                raw = self.read_source(url)
                variants = image_assets.cover_variants(raw)
            except (SourceUnavailable, image_assets.ImageRejected) as error:
                failed.append({'url': url, 'reason': str(error), 'rows': len(used_by)})
                self.stdout.write(self.style.WARNING(f'  skip  {label}: {error}'))
                continue
            digest, sized = variants
            card = len(sized[image_assets.DEFAULT_WIDTH])
            source_bytes += len(raw)
            webp_bytes += card
            new_url = image_assets.store_cover(raw, variants=variants) if apply else (
                image_assets.public_url(image_assets.cover_blob_name(digest, image_assets.DEFAULT_WIDTH))
            )
            converted[url] = new_url
            self.stdout.write(
                f'  ok    {label}: {len(raw) // 1024} kB -> {card // 1024} kB '
                f'({len(used_by)} row(s)) -> {new_url}'
            )

        manifest = [
            {'table': row['table'], 'key': row['key'], 'id': row['id'], 'old_url': url, 'new_url': converted[url]}
            for url, used_by in sources if url in converted for row in used_by
        ]
        self.stdout.write(
            f'Converted {len(converted)} source(s): {source_bytes // 1024} kB of originals -> '
            f'{webp_bytes // 1024} kB at {image_assets.DEFAULT_WIDTH}px; {len(failed)} skipped.'
        )
        if not apply:
            self.stdout.write('Dry run: nothing was stored and no row changed. Re-run with --apply --manifest <file>.')
            return

        with open(options['manifest'], 'w', encoding='utf-8') as handle:
            json.dump({'rows': manifest, 'skipped': failed}, handle, indent=2, default=str)
        self.stdout.write(f'Manifest written to {options["manifest"]} before any update.')

        updated = 0
        with connection.cursor() as cursor:
            for entry in manifest:
                cursor.execute(
                    f"""update {entry['table']}
                           set cover_image_url = %s, updated_at = CURRENT_TIMESTAMP
                         where {entry['key']} = %s and cover_image_url = %s""",
                    [entry['new_url'], entry['id'], entry['old_url']],
                )
                updated += cursor.rowcount
        if updated:
            # Every list that selects the column, and the payload build, cached it.
            from ...catalogue.api.cache_lifecycle import invalidate_curriculum_cache
            invalidate_curriculum_cache()
        self.stdout.write(self.style.SUCCESS(f'Updated {updated} of {len(manifest)} row(s).'))
