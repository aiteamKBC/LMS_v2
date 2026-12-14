"""Read-only check of both runtime aliases before any separately approved migration.

Does not run django.setup(), migrations or application startup hooks.
"""
import os
from pathlib import Path
import sys

import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
from django.conf import settings


def main():
    for alias in ('default', 'enrolment'):
        config = settings.DATABASES[alias]
        if config['ENGINE'] != 'django.db.backends.postgresql':
            raise RuntimeError('Expected explicit PostgreSQL Dev configuration')
        with psycopg.connect(dbname=config['NAME'], user=config['USER'], password=config['PASSWORD'],
                             host=config['HOST'], port=config.get('PORT') or 5432,
                             connect_timeout=15, options='-c default_transaction_read_only=on') as connection:
            identity = connection.execute("SELECT current_database(),current_setting('neon.branch_id',true),current_setting('transaction_read_only')").fetchone()
            if identity != ('neondb', 'br-raspy-sky-abvs8lq9', 'on'):
                raise RuntimeError('Runtime alias is not the authorized read-only Dev target')
            print(alias + ': verified neondb / br-raspy-sky-abvs8lq9 / read-only')


if __name__ == '__main__':
    main()
