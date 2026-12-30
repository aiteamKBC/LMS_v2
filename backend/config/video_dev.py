"""Explicit development settings. The new app is never installed on a shared database."""
import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

os.environ.update(CURRICULUM_WARM='0', ENGLAND_HOLIDAY_AUTO_SYNC='0',
                  COACH_DASHBOARD_BACKGROUND_REFRESH_ENABLED='false')
from .settings import *  # noqa: F403

if not DEBUG or RUN_APP_ON_TEST_BRANCH:
    raise ImproperlyConfigured('Video evidence requires the local development settings')
VIDEO_ROOT = (Path.home() / '.kbc-quality-video').resolve()
VIDEO_DB = os.environ.get('QH_VIDEO_STORE', '')
VIDEO_ALL_SOURCES = os.environ.get('QH_VIDEO_SCOPE') == 'all'
if VIDEO_DB == 'postgres':
    private = {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'quality_video_dev',
               'HOST': '127.0.0.1', 'PORT': int(os.getenv('QH_VIDEO_PORT', '55439')),
               'USER': 'quality_video_dev', 'PASSWORD': os.environ['QH_VIDEO_PASSWORD'],
               'OPTIONS': {'connect_timeout': 5}}
elif VIDEO_DB == 'sqlite':
    private = {'ENGINE': 'django.db.backends.sqlite3', 'NAME': VIDEO_ROOT / 'video.sqlite3',
               'OPTIONS': {'transaction_mode': 'IMMEDIATE', 'timeout': 10}}
else:
    raise ImproperlyConfigured('Select an isolated QH_VIDEO_STORE explicitly')
VIDEO_ROOT.mkdir(mode=0o700, exist_ok=True)
INSTALLED_APPS = [*INSTALLED_APPS, 'qms_api.video.apps.VideoConfig']
DATABASES = {**DATABASES, 'video': private}
DATABASE_ROUTERS = ['qms_api.video.apps.Router', *DATABASE_ROUTERS]
# For standalone setup and worker commands, even system checks must never open shared aliases.
VIDEO_STANDALONE = os.environ.get('QH_VIDEO_OFFLINE') == '1'
if VIDEO_STANDALONE:
    DATABASES = {'default': {'ENGINE':'django.db.backends.sqlite3','NAME':':memory:'}, 'video':private}
    CACHES = {'default': {'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}}
    EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    INTEGRATIONS_TEST_MODE = True
elif any(db.get('HOST') not in ('localhost','127.0.0.1','::1') for db in DATABASES.values()):
    raise ImproperlyConfigured('Video UI requires isolated local LMS aliases. Use QH_VIDEO_OFFLINE=1 for setup and worker.')
