"""Request threads share outage cooldowns; strict readers never use local data."""
from unittest import TestCase
from unittest.mock import patch

from django.core.cache.backends.redis import RedisCache
from config.cache_backends import ResilientRedisCache, SharedCacheUnavailable


class CacheCooldownTests(TestCase):
    def setUp(self):
        self.previous = ResilientRedisCache._circuits
        ResilientRedisCache._circuits = {}
        self.addCleanup(setattr, ResilientRedisCache, '_circuits', self.previous)

    def backend(self, server='redis://example.invalid:6379/0'):
        return ResilientRedisCache(server, {'KEY_PREFIX': 'cooldown-test'})

    def test_new_request_instances_do_not_retry_during_outage(self):
        with patch.object(RedisCache, 'get', side_effect=OSError('unreachable')) as read:
            self.assertIsNone(self.backend().get('absent'))
            for _ in range(10):
                self.assertIsNone(self.backend().get('absent'))
        self.assertEqual(read.call_count, 1)

    def test_strict_outage_is_shared_without_serving_local_values(self):
        with patch.object(RedisCache, 'get', side_effect=OSError('unreachable')) as read:
            for _ in range(3):
                backend = self.backend()
                backend._fallback.set('session', 'must-not-be-used')
                with self.assertRaises(SharedCacheUnavailable):
                    backend.strict('get', 'session')
        self.assertEqual(read.call_count, 1)

    def test_normal_outage_blocks_strict_retry_too(self):
        with patch.object(RedisCache, 'get', side_effect=OSError('unreachable')) as read:
            self.backend().get('absent')
            with self.assertRaises(SharedCacheUnavailable):
                self.backend().strict('get', 'absent')
        self.assertEqual(read.call_count, 1)

    def test_recovery_is_visible_to_other_instances(self):
        first, second = self.backend(), self.backend()
        with patch('config.cache_backends.time.monotonic', return_value=100), \
             patch.object(RedisCache, 'get', side_effect=OSError('unreachable')):
            first.get('absent')
        with patch('config.cache_backends.time.monotonic', return_value=131), \
             patch.object(RedisCache, 'get', return_value='fresh') as read:
            self.assertEqual(second.get('key'), 'fresh')
            self.assertEqual(first.get('key'), 'fresh')
        self.assertEqual(read.call_count, 2)
        self.assertEqual(first._degraded_until, 0)

    def test_other_cache_servers_remain_available(self):
        with patch.object(RedisCache, 'get', side_effect=OSError('unreachable')):
            self.backend().get('absent')
        with patch.object(RedisCache, 'get', return_value='other-server') as read:
            self.assertEqual(self.backend('redis://other.invalid:6379/0').get('key'), 'other-server')
        read.assert_called_once()
