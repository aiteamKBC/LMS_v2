"""Account-private reading preferences/notebook, isolated from learner records.

No content lookup, URL fetch, learner id or progress writer is available here.
The source fingerprint groups the signed-in person's own text notes only.
"""
import json
from django.db import DatabaseError, connections, transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_http_methods
from login.permissions import require_role
from .reading_workspace_contract import identity, validate

TABLE = '"Learner".reading_workspaces'


def _json(value):
    return json.loads(value) if isinstance(value, str) else value


def read(account_id, component, version):
    with connections['enrolment'].cursor() as cursor:
        cursor.execute(f'SELECT preferences,notes,revision FROM {TABLE} WHERE account_id=%s AND component_ref=%s AND document_version=%s',
                       [account_id, component, version])
        row = cursor.fetchone()
        cursor.execute(f'SELECT document_version,jsonb_array_length(notes),updated_at FROM {TABLE} WHERE account_id=%s AND component_ref=%s AND document_version<>%s ORDER BY updated_at DESC LIMIT 20',
                       [account_id, component, version])
        older = [{'version': item[0], 'notes': item[1], 'updatedAt': item[2].isoformat()} for item in cursor.fetchall()]
    return {'preferences': _json(row[0]) if row else None, 'notes': _json(row[1]) if row else [],
            'revision': row[2] if row else 0, 'previousVersions': older}


def save(account_id, component, version, payload):
    revision, preferences, notes = validate(payload)
    with transaction.atomic(using='enrolment'):
        with connections['enrolment'].cursor() as cursor:
            cursor.execute(f'SELECT notes FROM {TABLE} WHERE account_id=%s AND component_ref=%s AND document_version=%s',
                           [account_id, component, version])
            existing = cursor.fetchone()
            old = {item['id']: item for item in (_json(existing[0]) if existing else [])}
            now = timezone.now().isoformat()
            for note in notes:
                previous = old.get(note['id'], {})
                note['createdAt'] = previous.get('createdAt', now)
                note['updatedAt'] = previous.get('updatedAt', now) if all(previous.get(key) == note[key] for key in ('quote', 'note', 'colour')) else now
            cursor.execute(f'''INSERT INTO {TABLE} AS workspace (account_id,component_ref,document_version,preferences,notes)
                SELECT %s,%s,%s,%s::jsonb,%s::jsonb WHERE %s=0 OR EXISTS
                  (SELECT 1 FROM {TABLE} WHERE account_id=%s AND component_ref=%s AND document_version=%s)
                ON CONFLICT (account_id,component_ref,document_version) DO UPDATE
                SET preferences=EXCLUDED.preferences,notes=EXCLUDED.notes,revision=workspace.revision+1,updated_at=now()
                WHERE workspace.revision=%s RETURNING revision''',
                [account_id, component, version, json.dumps(preferences), json.dumps(notes), revision,
                 account_id, component, version, revision])
            row = cursor.fetchone()
            if row is None:
                return None
    return read(account_id, component, version)


@require_role('learner', 'staff', 'admin')
@require_http_methods(['GET', 'PUT'])
@ensure_csrf_cookie
@csrf_protect
def reading_workspace(request, component):
    try:
        component, version = identity(component, request.GET.get('version'))
        if request.GET.get('preview') == '1':
            return JsonResponse({'error': 'Preview notebooks are not saved to an account.'}, status=403)
        owner = request.login_account.pk
        if request.method == 'PUT':
            if len(request.body) > 256 * 1024:
                return JsonResponse({'error': 'Reading notebook is too large.'}, status=413)
            result = save(owner, component, version, json.loads(request.body))
            if result is None:
                return JsonResponse({'error': 'Your notebook changed elsewhere. Your unsaved notes are kept; reload before saving.', 'code': 'revision_conflict'}, status=409)
        else:
            result = read(owner, component, version)
        response = JsonResponse({**result, 'ownerId': owner, 'csrfToken': get_token(request), 'documentVersion': version})
    except (ValueError, TypeError, UnicodeDecodeError) as error:
        response = JsonResponse({'error': str(error)}, status=400)
    except DatabaseError:
        response = JsonResponse({'error': 'Your reading notebook is unavailable. Keep this page open and retry.'}, status=503)
    response['Cache-Control'] = 'private, no-store'
    return response
