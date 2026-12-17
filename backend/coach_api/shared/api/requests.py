"""Request-body parsing shared by coach endpoints."""

from coach_api.validation import parse_json_object


def parse_json_body(request) -> dict:
    return parse_json_object(request)
