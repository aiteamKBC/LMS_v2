"""Record a private time-limited approval. Never upload, change DB rows or alter a grant."""
from uuid import UUID
import psycopg
from django.db import connections, DatabaseError
from django.core.management.base import BaseCommand, CommandError
from qms_api.quality_stream.client import COLLECTIONS, StreamError
from qms_api.quality_stream.intake import approve
from qms_api.quality_stream.schema import SafetyError


class Command(BaseCommand):
    requires_system_checks=[]
    help='Operator-only. Bind a verified MP4 to an authorized LMS and Quality Hub identity.'
    def add_arguments(self,parser):
        parser.add_argument('kind',choices=['general','clip','recording'])
        parser.add_argument('--source-id',type=UUID)
        parser.add_argument('--filename',required=True,help='MP4 basename in the private media directory.')
        parser.add_argument('--login-id',type=int,required=True)
        parser.add_argument('--actor',type=UUID,required=True,help='Verified quality_user ID.')
        parser.add_argument('--target',required=True)
        parser.add_argument('--hours',type=int,default=24)
        parser.add_argument('--confirm-export',action='store_true')

    def handle(self,confirm_export,**opts):
        db=connections['default']
        if not confirm_export or db.vendor!='postgresql' or db.in_atomic_block or not db.get_autocommit():
            raise CommandError('Verified export approval and standalone PostgreSQL connection required.')
        try:
            db.ensure_connection()
            grant=approve(db.connection,**{k:opts[k] for k in
                          ('target','kind','source_id','filename','login_id','actor','hours')})
            return f'{grant.asset_id} | {COLLECTIONS[grant.route]} | local approval only'
        except (SafetyError,StreamError) as exc:
            raise CommandError(str(exc)) from None
        except (OSError,DatabaseError,psycopg.Error,ValueError):
            raise CommandError('Could not verify the database or private MP4. No upload attempted.') from None
