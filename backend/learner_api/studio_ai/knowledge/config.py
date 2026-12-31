import os
from django.conf import settings


def option(name, default=None):
    return getattr(settings, name, os.environ.get(name, default))


def enabled(name):
    return str(option(name, '')).lower() in ('1', 'true')


def namespace():
    value = str(option('STUDIO_KNOWLEDGE_NAMESPACE', '')).strip()
    if not value:
        raise RuntimeError('knowledge_namespace_required')
    return value
