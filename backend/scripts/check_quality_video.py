"""Offline video regression tests with real FFmpeg. No shared Django aliases."""
import os
from pathlib import Path
import sys
import tempfile
import unittest


def main():
    backend = Path(__file__).resolve().parents[1]
    sys.path.insert(0,str(backend))
    os.environ.update(DJANGO_SETTINGS_MODULE='config.video_dev',QH_VIDEO_STORE='sqlite',
                      QH_VIDEO_OFFLINE='1',INTEGRATIONS_TEST_MODE='true')
    import config.video_dev as cfg
    import django
    from django.core.management import call_command
    from django.db import connections,router
    with tempfile.TemporaryDirectory() as folder:
        cfg.VIDEO_SYNTHETIC_TEST = True
        cfg.VIDEO_ROOT = Path(folder)
        cfg.DATABASES['video']['NAME'] = cfg.VIDEO_ROOT/'video.sqlite3'
        django.setup()
        from qms_api.video.models import Render
        if (set(connections)!={'default','video'} or connections['default'].settings_dict['NAME']!=':memory:'
                or connections['video'].settings_dict['NAME']!=Path(folder)/'video.sqlite3'
                or router.db_for_write(Render)!='video' or router.allow_migrate('video','login')
                or router.allow_migrate('default','quality_video')):
            raise RuntimeError('Unverified test database')
        try:
            call_command('migrate','quality_video',database='video',interactive=False,skip_checks=True,verbosity=0)
            suite = unittest.defaultTestLoader.loadTestsFromName('qms_api.video.test_video')
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            return int(not result.wasSuccessful() or bool(result.skipped))
        finally:
            connections.close_all()


if __name__=='__main__':
    sys.exit(main())
