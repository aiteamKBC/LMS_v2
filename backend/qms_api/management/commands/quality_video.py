"""Run under config.video_dev. No network listeners, schedules or workflow hooks."""
import time
from django.apps import apps
from django.core.management.base import BaseCommand,CommandError


class Command(BaseCommand):
    requires_system_checks = []

    def add_arguments(self,parser):
        parser.add_argument('operation',choices=['once','worker','existing','sessions','report-recordings','live'])
        parser.add_argument('--poll',type=int,default=10)

    def handle(self,operation,poll,**kwargs):
        if not apps.is_installed('qms_api.video'):
            raise CommandError('Select config.video_dev and a private store.')
        from qms_api.video.apps import guard
        from qms_api.video import jobs,sources
        from django.db import close_old_connections
        guard()
        if operation in ('once','worker'):
            while True:
                close_old_connections()
                done = jobs.work()
                if operation=='once':
                    return 'Processed one attempt' if done else 'No work'
                if not done:
                    time.sleep(max(poll,2))
        else:
            try:
                from qms_api.video import excerpts
                rows=excerpts.inventory() if operation=='report-recordings' else sources.inventory(operation)
                for item in rows:
                    self.stdout.write(f'{item.kind} {item.key} {item.original} {item.state}')
            except Exception as exc:
                raise CommandError(f'Inventory unavailable ({type(exc).__name__})') from None
