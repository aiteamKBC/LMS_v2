"""GET or POST one learner activity's displayed status."""
import json
from old_otjh.service import ServiceError

from curriculum_api import schema_gate
from curriculum_api.activity_status.api.activity_override import resolve, save
from curriculum_api.activity_status.infrastructure.activity_store import TABLES, query, table
from django.db import DatabaseError, IntegrityError
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from login.permissions import require_access


@require_access('curriculum', 'coach', 'tutor')
@require_http_methods(['GET', 'POST'])
def activity_status(request, module_id, learner_id, component_id):
    try:
        if request.method == 'GET':
            schema_gate.require_tables(*TABLES)
            resolve(request.login_account, module_id, learner_id, component_id)
            changes = query(f'''SELECT revision,actor_id,reason,created_at,after_snapshot
                FROM {table(TABLES[1], 'curriculum')}
                WHERE learner_id=%s AND module_id=%s AND component_id=%s
                ORDER BY revision DESC LIMIT 50''', [learner_id, module_id, component_id])
            history = []
            for change in changes:
                snapshot = change.pop('after_snapshot')
                if isinstance(snapshot, str): snapshot = json.loads(snapshot)
                history.append({**change, 'displayStatus': snapshot['override']['display_status']})
            return JsonResponse({'history': history})
        payload = json.loads(request.body)
        if not isinstance(payload, dict):
            raise ValueError()
        return JsonResponse({'state': save(request.login_account, module_id, learner_id, component_id, payload)})
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({'error': 'Invalid request.'}, status=400)
    except ServiceError as exc:
        return JsonResponse({'error': str(exc), 'code': exc.code}, status=exc.status)
    except schema_gate.SchemaNotProvisioned as exc:
        return JsonResponse({'error': str(exc), 'code': 'schema_not_provisioned'}, status=503)
    except IntegrityError:
        return JsonResponse({'error': 'Activity references changed. Reload before saving.',
                             'code': 'record_changed'}, status=409)
    except DatabaseError:
        return JsonResponse({'error': 'Activity storage is unavailable. No changes were saved.', 'code': 'storage_unavailable'}, status=503)
