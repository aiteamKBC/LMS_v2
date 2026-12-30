"""Staff-only holiday reference data and explicit import/sync actions."""
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from login.permissions import require_role

from ... import country_calendars as calendars
from ...catalogue.application.calendar_reference import reference_payload
from ...catalogue.domain.calendar_policy import CalendarReferenceUnavailable, supported_country
from ...catalogue.infrastructure.calendar_country_reads import calendar_countries as read_calendar_countries, calendar_status_rows
from ...catalogue.domain.holiday_identity import england_calendar_rows
from ...catalogue.infrastructure.cache_runtime import curriculum_read_scope


@require_role('admin', 'staff')
@require_http_methods(['GET', 'POST'])
@curriculum_read_scope()
def country_calendars(request):
    from curriculum_api.catalogue.infrastructure import catalogue_sources
    from curriculum_api.catalogue.domain import values as catalogue_values
    from curriculum_api.catalogue.application import module_calendar
    from curriculum_api.catalogue.api import responses
    if request.method == 'GET':
        try:
            return JsonResponse(dict(countries=reference_payload(read_calendar_countries()), calendars=calendar_status_rows()))
        except CalendarReferenceUnavailable as exc:
            return responses.json_error(str(exc), status=503)
    payload = responses.json_body(request)
    if not isinstance(payload, dict):
        return responses.json_error('Invalid JSON body.')
    try:
        country = str(payload.get('country', '')).upper()
        start = catalogue_values.parse_date(payload.get('startDate'))
        end = catalogue_values.parse_date(payload.get('endDate')) or start
        if not start or not end or end < start or end.year - start.year > 6:
            return responses.json_error('Choose a delivery period of at most seven calendar years.')
        supported_country(country, read_calendar_countries())
        if country == 'GB':
            rows = [module_calendar.serialize_holiday_row(row) for row in england_calendar_rows(catalogue_sources.get_holiday_rows())]
        else:
            for year in range(start.year, end.year + 1):
                calendars.ensure_calendar(country, year)
            rows = calendars.holidays_for_period(country, start, end)
        return JsonResponse(dict(holidays=[row for row in rows if row['startDate'] <= end.isoformat()
                            and (row.get('endDate') or row['startDate']) >= start.isoformat()]))
    except (ValueError, TypeError) as exc:
        return responses.json_error(str(exc), status=503 if isinstance(exc, (calendars.CalendarUnavailable, CalendarReferenceUnavailable)) else 400)


@require_role('admin', 'staff')
@require_http_methods(['POST'])
def sync_country_calendars(request):
    from ...catalogue.application import england_holidays
    from curriculum_api.catalogue.api import cache_lifecycle
    from curriculum_api.catalogue.api import responses
    payload = responses.json_body(request)
    if not isinstance(payload, dict):
        return responses.json_error('Invalid JSON body.')
    country = str(payload.get('country', '')).upper()
    try:
        reference = read_calendar_countries()
        if country:
            supported_country(country, reference)
    except (CalendarReferenceUnavailable, calendars.CalendarUnavailable) as exc:
        return responses.json_error(str(exc), status=503)
    except (ValueError, TypeError) as exc:
        return responses.json_error(str(exc), status=400)
    if country and country != 'GB':
        saved = None
        try:
            year = int(payload.get('year', 0))
            if not 2000 <= year <= 2100:
                return responses.json_error('Choose a year between 2000 and 2100.', status=400)
            # This action updates saved calendars, never imports unused countries.
            saved = next((row for row in calendars.saved_calendars() if row['country'] == country and int(row['year']) == year), None)
            if saved is None:
                return responses.json_error('This country/year has not been imported.', status=404)
            row = calendars.ensure_calendar(country, year, force=True)
            return JsonResponse({'calendar': {**calendars.cache_status(row), 'status': 'ok'}})
        except (ValueError, TypeError) as exc:
            if isinstance(exc, calendars.RecordedSyncFailure) and saved:
                return JsonResponse({'calendar': calendars.record_sync_failure(saved, exc)}, status=207)
            return responses.json_error(str(exc), status=503 if isinstance(exc, (calendars.CalendarUnavailable, CalendarReferenceUnavailable)) else 400)
    england = england_holidays.run_sync(
        source='manual', apply=True, invalidate_curriculum_cache=cache_lifecycle.invalidate_curriculum_cache,
    )
    england_holidays.reset_auto_sync_state()
    results = calendars.sync_saved() if not country else []
    success = england.get('status') == 'ok' and all(row['status'] == 'ok' for row in results)
    return JsonResponse(dict(success=success, england=england, calendars=results), status=200 if success else 207)
