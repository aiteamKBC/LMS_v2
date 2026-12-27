"""Check status-only synchronization without external services or real data."""
import ipaddress
import os
from pathlib import Path
import socket
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
os.environ.update({
    "DJANGO_SETTINGS_MODULE": "config.settings_sqlite_test",
    "DJANGO_USE_SQLITE": "true", "CACHE_URL": "", "REDIS_URL": "",
    "CHAT_REDIS_URL": "", "CURRICULUM_WARM": "0",
})
sys.argv = ["manage.py", "test"]
original_connect = socket.socket.connect


def loopback_only(connection, address):
    # Windows creates asyncio's internal socket pair over loopback TCP.
    try:
        local = isinstance(address, tuple) and ipaddress.ip_address(address[0]).is_loopback
    except ValueError:
        local = False
    if not local:
        raise RuntimeError("External network access is forbidden during Aptem status checks.")
    return original_connect(connection, address)


def main():
    with patch.object(socket.socket, "connect", loopback_only):
        import django
        from django.conf import settings
        from django.test.runner import DiscoverRunner

        if any(config["ENGINE"] != "django.db.backends.sqlite3"
               for config in settings.DATABASES.values()):
            raise RuntimeError("Aptem status checks require exclusively SQLite aliases.")
        for config in settings.DATABASES.values():
            config["NAME"] = ":memory:"
        if any(config["BACKEND"] != "django.core.cache.backends.locmem.LocMemCache"
               for config in settings.CACHES.values()):
            raise RuntimeError("Aptem status checks require process-local caches.")
        django.setup()
        return int(bool(DiscoverRunner(verbosity=1).run_tests([
            "learner_api.test_aptem_status_only_sync",
        ])))


if __name__ == "__main__":
    raise SystemExit(main())
