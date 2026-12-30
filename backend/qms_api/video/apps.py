from django.apps import AppConfig
from django.conf import settings
from django.db import connections
from django.core.exceptions import ImproperlyConfigured


class VideoConfig(AppConfig):
    name = 'qms_api.video'
    label = 'quality_video'
    default_auto_field = 'django.db.models.BigAutoField'


def guard():
    db = connections['video'].settings_dict
    if settings.DEBUG and (
        (db['ENGINE'] == 'django.db.backends.sqlite3' and
         str(db['NAME']) in {':memory:', str(settings.VIDEO_ROOT / 'video.sqlite3')})
        or (db['ENGINE'] == 'django.db.backends.postgresql' and db['HOST'] == '127.0.0.1'
            and db['NAME'] == db['USER'] == 'quality_video_dev')
    ):
        return 'video'
    raise ImproperlyConfigured('Unsafe video database')


class Router:
    def db_for_read(self, model, **hints):
        if model._meta.app_label == 'quality_video':
            return guard()

    db_for_write = db_for_read

    def allow_migrate(self, db, app_label, **hints):
        if db == 'video' or app_label == 'quality_video':
            return db == 'video' and app_label == 'quality_video' and guard() == db
