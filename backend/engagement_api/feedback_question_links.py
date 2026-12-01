"""Validate the destination displayed by a Yes / No with Link question."""
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator


def validate_question_link(config):
    label, url = config.get('linkLabel'), config.get('linkUrl')
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 255:
        raise ValueError('Link text must contain between 1 and 255 characters.')
    if not isinstance(url, str) or not 1 <= len(url.strip()) <= 2048:
        raise ValueError('Link URL must contain between 1 and 2048 characters.')
    label, url = label.strip(), url.strip()
    try:
        URLValidator(schemes=['http', 'https'])(url)
    except ValidationError as exc:
        raise ValueError('Link URL must be a valid http:// or https:// address.') from exc
    return {**config, 'linkLabel': label, 'linkUrl': url}
