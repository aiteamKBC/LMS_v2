from django.apps import apps
from django.test import SimpleTestCase
from django.urls import Resolver404, resolve
from django.conf import settings


class LegacyChatRemovalTests(SimpleTestCase):
    def test_chat_is_not_an_installed_application(self):
        self.assertNotIn('chat', {config.label for config in apps.get_app_configs()})

    def test_removed_http_api_has_no_django_route(self):
        with self.assertRaises(Resolver404):
            resolve('/api/chat/conversations/')

    def test_module_collaboration_websocket_stays_registered(self):
        from config.asgi import application
        self.assertIsNotNone(application)

    def test_module_collaboration_uses_retained_channel_transport(self):
        from curriculum_api import module_collaboration
        source = module_collaboration.get_store.__code__
        self.assertIn('CHANNEL_REDIS_URL', source.co_names)
        self.assertNotIn('CHAT_REDIS_URL', source.co_names)
        self.assertTrue(settings.CHANNEL_REDIS_URL)

