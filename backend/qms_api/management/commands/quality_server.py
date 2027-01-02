"""Run only on an authorised backend host. Disabled by default."""
import json
import logging
import threading

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

log = logging.getLogger('qms_api.quality_server')


def dispatch_loop(done):
    # Run within the existing coach process. Do not keep a parked worker alive.
    while not done.is_set():
        try:
            from qms_api.quality_stream.automation import server
            if not server.enabled():
                return
            result = server.tick()
            if result['state'] not in ('idle','busy','paused'):
                log.info('quality_hub_dispatch=%s', result['state'])
        except Exception as exc:
            log.warning('quality_hub_dispatch_deferred=%s',type(exc).__name__)
        finally:
            connections.close_all()
        done.wait(900)


def serve(options):
    # A failure of the optional dispatcher must not change the coach command's
    # signal handlers, process lifetime, exit code or retry behaviour.
    done = threading.Event()
    worker = None
    try:
        import os
        if (os.getenv('QUALITY_HUB_AWS_ENABLED')=='true' and os.getenv('QUALITY_HUB_AWS_ROLE')=='dispatcher'
                and os.getenv('QUALITY_HUB_AWS_EXTERNAL_TICKS')!='true'):
            worker = threading.Thread(target=dispatch_loop, args=(done,), daemon=True, name='qh-dispatch')
            worker.start()
    except Exception as exc:
        log.warning('quality_hub_dispatch_unavailable=%s', type(exc).__name__)
        worker = None
    try:
        kw = {} if options['check_seconds'] is None else {'check_seconds':options['check_seconds']}
        return call_command('run_coach_jobs', **kw)
    finally:
        done.set()
        if worker:
            worker.join(timeout=1)


class Command(BaseCommand):
    requires_system_checks = []
    requires_migrations_checks = False
    help = 'On-demand Quality Hub task control. No action by default.'

    def add_arguments(self, parser):
        parser.add_argument('action', nargs='?', default='status',
                            choices=('status','init','tick','work','serve','pause','resume','receipts'))
        parser.add_argument('--nonce')
        parser.add_argument('--authorize-private-clips',action='store_true')
        parser.add_argument('--check-seconds',type=float)

    def handle(self,*args,**options):
        action = options['action']
        if ((action!='work' and options['nonce'] is not None) or
                (action!='init' and options['authorize_private_clips']) or
                (action!='serve' and options['check_seconds'] is not None)):
            raise CommandError('Unexpected server arguments.')
        if action=='serve':
            return serve(options)
        try:
            from qms_api.quality_stream.automation import server
            if action=='init':
                data = server.create(options['authorize_private_clips'])
            elif action=='work':
                data = server.work(options['nonce'])
            elif action in ('pause','resume'):
                data = server.set_pause(action=='pause')
            elif action=='tick':
                data = server.tick()
            elif action=='receipts':
                from qms_api.quality_stream.automation.receipts import drain
                data = drain()
            else:
                data = server.status()
            return json.dumps(data,sort_keys=True)
        except Exception as e:
            # Provider exception messages may include private URLs and credentials.
            raise CommandError('Quality server stopped (' + type(e).__name__ + '). Check the role, scope, configuration and state.') from None
