"""Single-process local Quality Hub. All shared databases remain read-only.

From backend, with the development venv active:
python manage.py runserver 127.0.0.1:8000 --noreload --settings=config.quality_preview
"""
import os
import sys

from django.core.exceptions import ImproperlyConfigured
from django.db.backends.signals import connection_created

if sys.argv[1:] not in (['runserver', '127.0.0.1:8000', '--noreload'],
                        ['runserver', '127.0.0.1:8000', '--noreload', '--settings=config.quality_preview']):
    raise ImproperlyConfigured('Quality preview requires the local single-process development server.')

os.environ.update(
    PGOPTIONS='-c default_transaction_read_only=on', LOGIN_SESSION_CACHE='false',
    CURRICULUM_WARM='0', COUNTRY_HOLIDAY_AUTO_SYNC='false', ENGLAND_HOLIDAY_AUTO_SYNC='0',
    COACH_DASHBOARD_BACKGROUND_REFRESH_ENABLED='false', COACH_DASHBOARD_SNAPSHOT_SCHEDULE='false',
    COACH_EFFECTIVENESS_EMAIL_SCHEDULE='false', SESSION_RESULTS_AUTOMATIC='false',
    FEEDBACK_QUALITY_TICKET_WORKER='false', CATCHUP_REMINDERS_ENABLED='false',
    LMS_GRAPH_WAKEUPS='false', LMS_BATCH_LOAD_METRICS='false', QH_MOMENT_STORE='',
)
from .settings import *  # noqa: F403

if not DEBUG or RUN_APP_ON_TEST_BRANCH:
    raise ImproperlyConfigured('Local development settings required.')
for _db in DATABASES.values():
    if _db['ENGINE'] != 'django.db.backends.postgresql':
        raise ImproperlyConfigured('Expected PostgreSQL for the read-only preview.')
    _db.setdefault('OPTIONS', {})['options'] = '-c default_transaction_read_only=on'


def require_ro(sender, connection, **kwargs):
    with connection.cursor() as cursor:
        cursor.execute("select current_database(),current_setting('transaction_read_only')")
        if cursor.fetchone() != (connection.settings_dict['NAME'], 'on'):
            raise ImproperlyConfigured('Expected a read-only preview connection.')


connection_created.connect(require_ro)
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
CHANNEL_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
ALLOWED_HOSTS = ['localhost', '127.0.0.1', '[::1]']
