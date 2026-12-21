"""Read-only views of a scoped learner's learning: courses, progress, materials, components, quizzes and their files.

Moved from login/advanced_admin.py unchanged.
"""
import json
from copy import copy
from urllib.parse import quote

from django.db import DatabaseError
from django.http import HttpResponseRedirect, JsonResponse, QueryDict
from django.views.decorators.http import require_GET
from learner_api.constants import ACCESS_ADVANCED_ADMIN
from learner_api.models import EnrolmentUser
from login.learner_review.infrastructure.learner_scope import _profile_in_scope, _scoped_component
from login.permissions import require_access


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_learning(request, profile_id):
    """Use the same owned WordPress catalogue and progress as My Learning."""
    try:
        profile = _profile_in_scope(profile_id)
        if profile is None:
            return JsonResponse({'error': 'Learner not found.'}, status=404)
        if profile.enrolment_id is None:
            return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)
        from learner_api.learner_detail import build_learner_detail
        from learner_api.student_activity import student_activity
        source = EnrolmentUser.all_learners.get(pk=profile.enrolment_id)
        current = build_learner_detail(source, source.id, compact=True, read_only=True)
        delegated = copy(request)
        delegated.GET = QueryDict('')
        delegated.path = delegated.path_info = (
            f'/learner_api/student-activity/commercial/{profile.enrolment_id}/')
        historical = student_activity(delegated, 'commercial', profile.enrolment_id)
        if historical.status_code != 200:
            return historical
        history = json.loads(historical.content)
        for key, url in (history.get('covers') or {}).items():
            if url.startswith('/curriculum_api/curriculum/uploads/'):
                history['covers'][key] = (
                    f'/login_api/advanced-admin/learners/{profile_id}/learning/covers/'
                    f'{quote(str(key), safe="")}/')
        return JsonResponse({'current': current, 'historical': history})
    except EnrolmentUser.DoesNotExist:
        return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)
    except DatabaseError:
        return JsonResponse({'error': 'Learning record is unavailable.'}, status=503)


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_wordpress_courses(request, profile_id):
    """Read verified WordPress memberships and activity results for one learner."""
    profile = _profile_in_scope(profile_id)
    if profile is None:
        return JsonResponse({'error': 'Learner not found.'}, status=404)
    if profile.enrolment_id is None:
        return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)

    from audit_api.last_audit_ledger_views import _connection, _is_completed
    from learner_api import subject_source

    try:
        with _connection().cursor() as cursor:
            source = subject_source.read_learner(cursor, profile.aptem_id, profile.email)
        if source is None:
            return JsonResponse({'error': 'Verified WordPress courses are unavailable.'}, status=503)
        courses = []
        for group in source['groups']:
            activities = []
            for row in subject_source.source_rows(group):
                completed = _is_completed(row)
                started = completed or str(row.get('status') or '').strip().lower() not in ('', 'not_started', 'not started')
                started = started or any(row.get(flag) is True for flag in (
                    'video_started', 'reading_viewed', 'quiz_attempted'))
                activities.append({
                    'id': row['activity_id'], 'title': row.get('title') or 'Untitled activity',
                    'type': row.get('activity_type') or 'activity',
                    'completed': completed, 'started': started,
                })
            completed_count = sum(row['completed'] for row in activities)
            if completed_count > 5:
                courses.append({
                    'id': group['id'], 'title': group['name'],
                    'activities': activities,
                    'completedActivities': completed_count,
                    'startedActivities': sum(row['started'] for row in activities),
                })
    except (DatabaseError, OSError, ValueError, TypeError, KeyError):
        return JsonResponse({'error': 'Verified WordPress courses are unavailable.'}, status=503)
    return JsonResponse({'courses': courses, 'source': 'wordpress-live'})


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_module_progress(request, profile_id):
    """Read the learner's canonical module metrics behind the explicit scope gate."""
    try:
        profile = _profile_in_scope(profile_id)
        if profile is None:
            return JsonResponse({'error': 'Learner not found.'}, status=404)
        if profile.enrolment_id is None:
            return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)
        from learner_api import canonical_learning
        from learner_api.training_plan_dashboard import (
            TRAINING_PLAN_SOURCE_FIELDS, read_dashboard,
        )
        from old_otjh.service import ServiceError

        source = (EnrolmentUser.all_learners.only(*TRAINING_PLAN_SOURCE_FIELDS)
                  .get(pk=profile.enrolment_id))
        source._canonical_profile = canonical_learning.require_profile(profile.enrolment_id)
        progress = read_dashboard(source, section='overview')
        from learner_api.dashboard_metrics import coach_otjh_target_to_date
        metrics = canonical_learning.metrics_bulk([source.pk], learner_workspace=True).get(source.pk)
        target_as_of_today = coach_otjh_target_to_date(source, metrics['otjh']) if metrics else None
        # This screen needs metrics and module identity, not booking links,
        # review records or coach contact details from the full dashboard.
        return JsonResponse({'progress': {
            'modules': progress['modules'],
            'moduleLinks': progress['moduleLinks'],
            'moduleProgress': progress['moduleProgress'],
            'months': progress['months'],
            'programmeStartDate': progress.get('programmeStartDate'),
            'programmeEndDate': progress.get('programmeEndDate'),
            'targetAsOfToday': target_as_of_today,
            'actual': progress['actual'],
            'actualAvailable': progress['actualAvailable'],
            'sessions': [{key: session.get(key) for key in (
                'id', 'moduleId', 'title', 'start', 'end', 'minutes', 'status', 'attended',
            )} for session in progress['sessions']],
        }})
    except EnrolmentUser.DoesNotExist:
        return JsonResponse({'error': 'Learner LMS link is unavailable.'}, status=409)
    except ServiceError as error:
        return JsonResponse({'error': str(error)}, status=error.status)
    except DatabaseError:
        return JsonResponse({'error': 'Module progress is unavailable.'}, status=503)


def _legacy_material_response(request, profile, group_id, activity_id):
    from learner_api.student_activity import _material_response, _owned_material
    from login.advanced_admin_activity import (
        _saved_pdf_source, saved_extra_pdf_source, saved_kbc_source_url,
        saved_media_metadata, saved_office_embed,
    )

    try:
        aptem_id, stored = _owned_material('commercial', profile.enrolment_id, group_id, activity_id)
    except LookupError:
        return JsonResponse({'error': 'Activity not found.'}, status=404)
    except DatabaseError:
        return JsonResponse({'error': 'Activity is temporarily unavailable.'}, status=503)

    row = stored['_source']
    schema = row.get('_material_schema') or {}
    source = schema.get('source') if isinstance(schema.get('source'), dict) else {}
    attachments = source.get('attachments') or []
    # A saved iframe without separate attachments is already the material's
    # source. Avoid scanning the legacy archive tables before returning it.
    # A verified, single pending PDF can use its scoped source for the same
    # reason; keep archive recovery for any other listed attachments.
    fast_pdf = (not row.get('_material_blob_ready') and schema.get('content_type') == 'pdf'
                and len(attachments) == 1 and isinstance(attachments[0], dict)
                and bool(_saved_pdf_source(stored, activity_id,
                                           str(attachments[0].get('attachment_id') or ''))))
    fast_office = (not row.get('_material_blob_ready') and len(attachments) == 1
                   and bool(saved_office_embed(stored)))
    extra_pdfs = []
    if (not row.get('_material_blob_ready') and len(attachments) > 1 and saved_office_embed(stored)):
        for attachment in attachments[1:]:
            if not isinstance(attachment, dict):
                break
            reference = str(attachment.get('attachment_id') or '')
            if not saved_extra_pdf_source(stored, reference):
                break
            extra_pdfs.append((reference, str(attachment.get('filename') or
                                              attachment.get('file_title') or 'Attached PDF')))
    fast_extra_pdfs = len(extra_pdfs) == len(attachments) - 1 and bool(extra_pdfs)
    response = _material_response(request, profile.enrolment_id, aptem_id, stored,
                                  kind='commercial', group_id=group_id,
                                  attachment_resolver=(lambda _reference: '')
                                  if not attachments or fast_pdf or fast_office or fast_extra_pdfs else None)
    if response.status_code == 200:
        response['X-Has-Quiz-Review'] = '1' if row.get('quiz_id') or schema.get('quiz') else '0'
        payload = json.loads(response.content)
        metadata = saved_media_metadata(schema)
        if metadata['kind'] in {'video', 'audio'}:
            for item in payload.get('media') or []:
                if saved_kbc_source_url(item.get('url')):
                    item['kind'] = metadata['kind']
                    if metadata['file_name']:
                        item['file_name'] = metadata['file_name']
                    if metadata['mime_type']:
                        item['content_type'] = metadata['mime_type']
        if fast_extra_pdfs:
            unavailable = list(payload.get('unavailable_attachments') or [])
            for reference, title in extra_pdfs:
                if not any(str(item.get('attachment_id') or '') == reference or
                           (item.get('url') or '').endswith(f'/files/{reference}/')
                           for item in payload['media']):
                    payload['media'].append({
                        'kind': 'pdf',
                        'url': (f'/login_api/advanced-admin/learners/{profile.id}/learning/material/'
                                f'{group_id}/{activity_id}/files/{reference}/'),
                        'title': title, 'file_name': title, 'can_embed': True,
                    })
                if title in unavailable:
                    unavailable.remove(title)
            payload['unavailable_attachments'] = unavailable
        response.content = json.dumps(payload)
    return response


def _inline_admin_pdf(response):
    """Permit only a scoped PDF response to load in this page's same-origin iframe."""
    content_type = response.get('Content-Type', '').split(';', 1)[0].strip().lower()
    if response.status_code in (200, 206) and content_type == 'application/pdf':
        response['X-Frame-Options'] = 'SAMEORIGIN'
        if response.get('Content-Disposition', '').lower().startswith('attachment'):
            response['Content-Disposition'] = 'inline; filename="material.pdf"'
        response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_cover(request, profile_id, cover_key):
    """Serve only a cover named in this learner's course catalogue."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Course cover not found.'}, status=404)
    from learner_api.student_activity import student_activity

    delegated = copy(request)
    delegated.GET = QueryDict('')
    delegated.path = delegated.path_info = (
        f'/learner_api/student-activity/commercial/{profile.enrolment_id}/')
    response = student_activity(delegated, 'commercial', profile.enrolment_id)
    if response.status_code != 200:
        return response
    url = (json.loads(response.content).get('covers') or {}).get(cover_key) or ''
    marker = '/curriculum_api/curriculum/uploads/'
    if not url.startswith(marker):
        return JsonResponse({'error': 'Course cover not found.'}, status=404)
    from curriculum_api.catalogue.api.adapters import curriculum_uploaded_file

    return curriculum_uploaded_file(request, url[len(marker):])


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_material(request, profile_id, group_id, activity_id):
    """Read the learner's original activity player without granting learner APIs."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Activity not found.'}, status=404)
    response = _legacy_material_response(request, profile, group_id, activity_id)
    if response.status_code != 200:
        return response
    payload = json.loads(response.content)
    # The player may display the historical quiz and media, but cannot start
    # an attempt or receive a learner CSRF token through this review route.
    payload['can_attempt'] = False
    payload['csrf_token'] = ''
    payload['has_quiz_review'] = response.get('X-Has-Quiz-Review') == '1'
    original = (f'/learner_api/student-activity/commercial/{profile.enrolment_id}/'
                f'{group_id}/{activity_id}/')
    scoped = (f'/login_api/advanced-admin/learners/{profile_id}/learning/material/'
              f'{group_id}/{activity_id}/')
    for index, item in enumerate(payload.get('media') or []):
        url = item.get('url') or ''
        if url.startswith(original):
            item['url'] = scoped + url[len(original):]
        elif url.startswith('/curriculum_api/curriculum/uploads/'):
            item['url'] = f'{scoped}media/{index}/'
        elif item.get('kind') in ('video', 'audio'):
            from login.advanced_admin_activity import saved_google_drive_file_id, saved_kbc_source_url
            if saved_google_drive_file_id(url) or saved_kbc_source_url(url):
                item['url'] = f'{scoped}media/{index}/'
    # The imported manifest may list the same PDF as both the playable reading
    # and a later attachment. Do not label that playable file unavailable.
    if 'unavailable_attachments' in payload:
        unavailable = list(payload['unavailable_attachments'] or [])
        for item in payload.get('media') or []:
            if (item.get('kind') == 'pdf' and item.get('attachment_id')
                    and item.get('url') == f'{scoped}files/{item["attachment_id"]}/'
                    and item.get('file_name') in unavailable):
                unavailable.remove(item['file_name'])
        payload['unavailable_attachments'] = unavailable
    # Stored Office embeds remain usable even when a PPT backup has not been
    # copied yet. Never wrap an Office iframe inside another Office iframe.
    if any(item.get('kind') == 'document' and
           (item.get('url') or '') == scoped + 'source-file/' for item in payload.get('media') or []):
        from learner_api.student_activity import _owned_material
        from login.advanced_admin_activity import saved_office_embed

        try:
            _aptem_id, stored = _owned_material('commercial', profile.enrolment_id, group_id, activity_id)
        except LookupError:
            return JsonResponse({'error': 'Activity not found.'}, status=404)
        except DatabaseError:
            return JsonResponse({'error': 'Activity file is unavailable.'}, status=503)
        office = saved_office_embed(stored)
        if office:
            for item in payload.get('media') or []:
                if item.get('kind') == 'document' and item.get('url') == scoped + 'source-file/':
                    item['url'] = office
    result = JsonResponse(payload)
    result['Cache-Control'] = 'private, no-store'
    return result


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_legacy_quiz_review(request, profile_id, group_id, activity_id, kind):
    """Reveal saved answer keys only inside an approved Advanced Admin review."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Quiz not found.'}, status=404)
    from login.advanced_admin_activity import legacy_quiz_review

    try:
        quiz = legacy_quiz_review(profile, group_id, activity_id, kind)
    except (LookupError, EnrolmentUser.DoesNotExist):
        return JsonResponse({'error': 'Quiz not found.'}, status=404)
    except (DatabaseError, ValueError, TypeError, KeyError):
        return JsonResponse({'error': 'Quiz review is unavailable.'}, status=503)
    response = JsonResponse({'quiz': quiz})
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_component_quiz_review(request, profile_id, component_id):
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Quiz not found.'}, status=404)
    from login.advanced_admin_activity import native_quiz_review

    try:
        _source, component = _scoped_component(profile, component_id)
        if component is None:
            return JsonResponse({'error': 'Quiz not found.'}, status=404)
        quiz = native_quiz_review(profile, component_id, component)
    except (LookupError, EnrolmentUser.DoesNotExist):
        return JsonResponse({'error': 'Quiz not found.'}, status=404)
    except (DatabaseError, ValueError, TypeError, KeyError):
        return JsonResponse({'error': 'Quiz review is unavailable.'}, status=503)
    response = JsonResponse({'quiz': quiz})
    response['Cache-Control'] = 'private, no-store'
    return response


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_material_media(request, profile_id, group_id, activity_id, media_index):
    """Stream a private archived upload only when that activity lists it."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Activity file not found.'}, status=404)
    response = _legacy_material_response(request, profile, group_id, activity_id)
    if response.status_code != 200:
        return response
    media = json.loads(response.content).get('media') or []
    url = media[media_index].get('url') or '' if media_index < len(media) else ''
    if media_index < len(media) and media[media_index].get('kind') in ('video', 'audio'):
        from login.advanced_admin_activity import (
            live_kbc_media_response, saved_google_drive_file_id, saved_kbc_source_url,
        )
        file_id = saved_google_drive_file_id(url)
        if file_id:
            from login.advanced_admin_activity import saved_google_drive_response
            return saved_google_drive_response(request, file_id)
        if saved_kbc_source_url(url):
            return live_kbc_media_response(request, activity_id, media[media_index]['kind'])
    marker = '/curriculum_api/curriculum/uploads/'
    if not url.startswith(marker):
        return JsonResponse({'error': 'Activity file not found.'}, status=404)
    from curriculum_api.catalogue.api.adapters import curriculum_uploaded_file

    return _inline_admin_pdf(curriculum_uploaded_file(request, url[len(marker):]))


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_material_file(request, profile_id, group_id, activity_id, attachment_id=None):
    """Serve only a file owned by one approved learner and activity."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Activity file not found.'}, status=404)
    from learner_api.student_activity import _owned_material, source_material_file, subject_file

    if attachment_id is None:
        return _inline_admin_pdf(source_material_file(request, 'commercial', profile.enrolment_id,
                                                      group_id, activity_id))
    from login.advanced_admin_activity import _saved_pdf_source, saved_extra_pdf_response, saved_pdf_response

    try:
        _aptem_id, stored = _owned_material('commercial', profile.enrolment_id, group_id, activity_id)
    except LookupError:
        return JsonResponse({'error': 'Activity file not found.'}, status=404)
    except DatabaseError:
        return JsonResponse({'error': 'Activity file is unavailable.'}, status=503)
    pending_pdf = (not stored['_source'].get('_material_blob_ready')
                   and bool(_saved_pdf_source(stored, activity_id, attachment_id)))
    early_result = saved_pdf_response(request, stored, activity_id, attachment_id) if pending_pdf else None
    if early_result is not None and early_result.status_code in (200, 206):
        return _inline_admin_pdf(early_result)

    extra_result = saved_extra_pdf_response(request, stored, attachment_id)
    if extra_result is not None and extra_result.status_code in (200, 206):
        return _inline_admin_pdf(extra_result)

    response = subject_file(request, 'commercial', profile.enrolment_id,
                            group_id, activity_id, attachment_id)
    location = response.get('Location', '')
    marker = '/curriculum_api/curriculum/uploads/'
    if response.status_code in (301, 302) and location.startswith(marker):
        from curriculum_api.catalogue.api.adapters import curriculum_uploaded_file
        served = curriculum_uploaded_file(request, location[len(marker):])
        if served.status_code != 404:
            return _inline_admin_pdf(served)
        response = served
    if response.status_code == 404:
        fallback = early_result if early_result is not None else saved_pdf_response(
            request, stored, activity_id, attachment_id)
        if fallback is not None:
            return _inline_admin_pdf(fallback)
        if extra_result is not None:
            return _inline_admin_pdf(extra_result)
    return _inline_admin_pdf(response)


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_component(request, profile_id, component_id):
    """Read authored current activity content under the same learner scope."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Activity not found.'}, status=404)
    try:
        source, component = _scoped_component(profile, component_id)
        if component is None:
            return JsonResponse({'error': 'Activity not found.'}, status=404)
        if component.get('hasReadingContent') and not component.get('contentHtml'):
            from learner_api.learner_detail import _reading_content
            reading = _reading_content(source, component_id)
            if reading:
                component['contentHtml'] = reading['contentHtml']
        response = JsonResponse({'component': component})
        response['Cache-Control'] = 'private, no-store'
        return response
    except (EnrolmentUser.DoesNotExist, DatabaseError):
        return JsonResponse({'error': 'Activity is unavailable.'}, status=503)


@require_GET
@require_access(ACCESS_ADVANCED_ADMIN)
def learner_component_file(request, profile_id, component_id, slot):
    """Open only a URL authored on this learner's assigned component."""
    profile = _profile_in_scope(profile_id)
    if profile is None or profile.enrolment_id is None:
        return JsonResponse({'error': 'Activity file not found.'}, status=404)
    try:
        _source, component = _scoped_component(profile, component_id)
        if component is None:
            return JsonResponse({'error': 'Activity file not found.'}, status=404)
        if slot in {'resource', 'video', 'audio'}:
            url = component.get({'resource': 'resourceUrl', 'video': 'videoUrl',
                                 'audio': 'audioUrl'}[slot]) or ''
        elif slot.startswith('file-') and slot[5:].isdigit():
            files = component.get('files') or []
            index = int(slot[5:])
            url = (files[index].get('url') or '') if index < len(files) and isinstance(files[index], dict) else ''
        else:
            url = ''
        marker = '/curriculum_api/curriculum/uploads/'
        if url.startswith(marker):
            from curriculum_api.catalogue.api.adapters import curriculum_uploaded_file
            return curriculum_uploaded_file(request, url[len(marker):])
        if url.startswith(('https://', 'http://')):
            response = HttpResponseRedirect(url)
            response['Cache-Control'] = 'private, no-store'
            return response
        return JsonResponse({'error': 'Activity file not found.'}, status=404)
    except (EnrolmentUser.DoesNotExist, DatabaseError):
        return JsonResponse({'error': 'Activity file is unavailable.'}, status=503)
