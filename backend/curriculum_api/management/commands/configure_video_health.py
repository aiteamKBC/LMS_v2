"""Enable only the existing worker's sanitized incident heartbeat."""
import hashlib

from django.core.management.base import BaseCommand
from django.db import transaction

from curriculum_api.models import CurriculumVideoImport
from curriculum_api.recording_health import CONTROL_ID,CONTROL_KIND


class Command(BaseCommand):
    help = 'Enable or disable sanitized video-worker reporting; never process or publish a video.'

    def add_arguments(self,parser):
        options=parser.add_mutually_exclusive_group(required=True)
        options.add_argument('--enable',action='store_true')
        options.add_argument('--disable',action='store_true')
        visual=parser.add_mutually_exclusive_group()
        visual.add_argument('--visual-diagnostics',action='store_true',dest='visual_diagnostics',default=None)
        visual.add_argument('--no-visual-diagnostics',action='store_false',dest='visual_diagnostics')

    def handle(self,*args,**options):
        with transaction.atomic():
            row,_=CurriculumVideoImport.objects.get_or_create(pk=CONTROL_ID,defaults={
                'target_kind':CONTROL_KIND,'fingerprint':hashlib.sha256(b'lms:video-worker-health:v1').hexdigest(),
                'status':'reserved','title':'Video worker health reporting','scope':{}})
            row=CurriculumVideoImport.objects.select_for_update().get(pk=CONTROL_ID,target_kind=CONTROL_KIND)
            row.scope={**row.scope,'enabled':bool(options['enable'])}
            if options.get('visual_diagnostics') is not None:
                row.scope['visual_diagnostics']=options['visual_diagnostics']
            row.lease_until=None
            row.save(update_fields=['scope','lease_until','updated_at'])
        self.stdout.write('Sanitized worker reporting '+('enabled.' if options['enable'] else 'disabled.'))
