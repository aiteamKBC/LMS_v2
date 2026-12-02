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

    def handle(self,*args,**options):
        with transaction.atomic():
            row,_=CurriculumVideoImport.objects.get_or_create(pk=CONTROL_ID,defaults={
                'target_kind':CONTROL_KIND,'fingerprint':hashlib.sha256(b'lms:video-worker-health:v1').hexdigest(),
                'status':'reserved','title':'Video worker health reporting','scope':{}})
            row=CurriculumVideoImport.objects.select_for_update().get(pk=CONTROL_ID,target_kind=CONTROL_KIND)
            row.scope={**row.scope,'enabled':bool(options['enable'])}
            row.lease_until=None
            row.save(update_fields=['scope','lease_until','updated_at'])
        self.stdout.write('Sanitized worker reporting '+('enabled.' if options['enable'] else 'disabled.'))
