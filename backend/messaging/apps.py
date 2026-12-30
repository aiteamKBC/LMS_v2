from django.apps import AppConfig
from django.conf import settings
from django.core import checks


def one_chat_only(app_configs, **kwargs):
    """Two live chats would split one conversation between two sets of tables."""
    if settings.MESSAGING_ENABLED and settings.KBC_MOBILE_COMMS_ENABLED:
        return [checks.Error('MESSAGING_ENABLED and KBC_MOBILE_COMMS_ENABLED cannot both be on.', id='messaging.E001')]
    return []


def realtime_settings(app_configs, **kwargs):
    from .realtime import problem

    found = problem()
    return [checks.Error(found, id='messaging.E002')] if found else []


class MessagingConfig(AppConfig):
    name = 'messaging'
    default_auto_field = 'django.db.models.BigAutoField'

    def ready(self):
        checks.register(one_chat_only)
        checks.register(realtime_settings)
