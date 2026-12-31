"""Disposable loopback PostgreSQL only; never import deployment settings/.env."""
from pathlib import Path
import os
from django.apps import AppConfig

class CanonicalLearnerConfig(AppConfig):
    name = 'learner_api'

class CanonicalLoginConfig(AppConfig):
    name = 'login'

class CanonicalCurriculumConfig(AppConfig):
    name = 'curriculum_api'

SECRET_KEY = 'isolated-community-fixtures-only'
DEBUG = True
USE_TZ = True
TIME_ZONE = 'Europe/London'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
INSTALLED_APPS = ['django.contrib.auth', 'django.contrib.contenttypes',
                 'studio_community.test_settings.CanonicalLearnerConfig',
                 'studio_community.test_settings.CanonicalLoginConfig',
                 'studio_community.test_settings.CanonicalCurriculumConfig', 'studio_community']
COMMUNITY_TEST_DATABASE = os.environ.get('STUDIO_COMMUNITY_TEST_DB', 'studio_community_test')
if COMMUNITY_TEST_DATABASE not in ('studio_community_test', 'studio_community_schema_test'):
    raise ValueError('Only the two explicitly isolated Community test databases are allowed.')
DATABASES = {'default': {'ENGINE': 'django.db.backends.postgresql', 'NAME': COMMUNITY_TEST_DATABASE,
    'USER': 'community_fixture', 'HOST': '127.0.0.1', 'PORT': '55483',
    'OPTIONS': {'connect_timeout': 3}, 'TEST': {'NAME': 'test_studio_community'}}}
DATABASES['enrolment'] = dict(DATABASES['default'])
DATABASE_ROUTERS = []
ROOT_URLCONF = 'studio_community.test_urls'
MIDDLEWARE = ['django.middleware.csrf.CsrfViewMiddleware']
ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'testserver']
MIGRATION_MODULES = {'learner_api': None, 'login': None, 'curriculum_api': None}
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
BASE_DIR = Path(__file__).resolve().parents[1]
SESSION_COOKIE_SECURE = False
PASSWORD_HASHERS = ['django.contrib.auth.hashers.MD5PasswordHasher']

