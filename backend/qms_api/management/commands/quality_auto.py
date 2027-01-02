"""Setup is explicit. A run scans a bounded source queue and exits."""
import json
from pathlib import Path
from django.core.management.base import BaseCommand,CommandError
from qms_api.quality_stream.automation import runner
from qms_api.quality_stream.client import StreamError
from qms_api.quality_stream.schema import SafetyError

class Command(BaseCommand):
    requires_system_checks=[]
    requires_migrations_checks=False
    help='New ready coaching recordings in one authorised collection. Default local previews.'
    def add_arguments(self,p):
        p.add_argument('action',choices=('init','run','status','check'))
        p.add_argument('--config',required=True)
        p.add_argument('--target')
        p.add_argument('--collection')
        p.add_argument('--coach')
        p.add_argument('--authorize-private-clips',action='store_true')
    def handle(self,*a,**o):
        try:
            path=Path(o['config'])
            if o['action'] in ('init','check'):
                runner.prerequisites()
            if o['action']=='check':
                cfg=runner.load(path)
                runner.guard(path,cfg)
                runner.sources.list_ready(cfg,'')
                if cfg['mode']=='deliver':
                    runner.publish.check_ready(cfg['target'])
                return 'Local requirements and source scope checked for '+cfg['mode']+'.'
            if o['action']=='init':
                cfg=runner.init(path,o['target'],o['collection'],o['coach'],o['authorize_private_clips'])
                return f"{cfg['mode']} | future sessions from {cfg['since']} | collection {cfg['collection']}"
            if any(o[k] for k in ('target','collection','coach','authorize_private_clips')):
                raise CommandError('Set source and permissions only at init.')
            return json.dumps(runner.run(path,o['action']=='status'),sort_keys=True)
        except CommandError:
            raise
        except (StreamError,SafetyError,runner.graph_media.GraphError,runner.ai.Refuse) as err:
            raise CommandError(str(err)) from None
        except Exception as err:
            raise CommandError('Quality auto stopped. Check target, scope, installation and connectivity. '+type(err).__name__) from None
