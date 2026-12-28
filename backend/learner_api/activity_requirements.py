"""Required work is independent of time spent and optional video allocations."""
from decimal import Decimal
from math import isfinite


def has_required_hours(value):
    return (isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
            and isfinite(value) and value > 0)


def optional_video_fields(component_id, kind, settings):
    # Bind the exemption to the original video even when a copy inherits settings.
    if (component_id and str(kind).strip().lower() == 'video'
            and settings.get('optionalVideoComponentId') == str(component_id)):
        return {'optionalVideo': True}
    return {}


def is_optional_video(component):
    return component.get('optionalVideo') is True and str(component.get('type')).strip().lower() == 'video'


def is_required_component(component):
    return has_required_hours(component.get('expectedOtjh')) and not is_optional_video(component)


def required_counts(items):
    """Count required activities after deduplication without changing planned or actual time."""
    required = [item for item in items if item.get('required') is True
                or is_required_component(item.get('component') or {})]
    return len(required), sum(item['completed'] for item in required)
