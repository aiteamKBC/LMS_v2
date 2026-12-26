"""Mail settings read from the environment across the accepted spellings; never returns values to callers that publish them.

Moved from login/email_azure.py unchanged.
"""
import os


def _setting(name, default=""):
    return (os.environ.get(name) or default).strip()


#: Each mail setting and the env names it accepts, most-preferred first. The
#: ``AZURE_LOGIN_APP_*`` / ``AZURE_EMAIL`` spellings are what this deployment's
#: .env actually uses; the ``AZURE_MAIL_*`` names stay primary because they are
#: what AZURE_SETUP.md documents and what a fresh deployment would copy.
#:
#: Note what is absent: ``MICROSOFT_*``. See the module docstring — reusing the
#: calendar app's credentials here produces a confident 403, not a working send.
_SETTING_SOURCES = {
    "tenant_id": ("AZURE_MAIL_TENANT_ID", "AZURE_LOGIN_APP_TENANT_ID"),
    "client_id": ("AZURE_MAIL_CLIENT_ID", "AZURE_LOGIN_APP_CLIENT_ID"),
    "client_secret": ("AZURE_MAIL_CLIENT_SECRET", "AZURE_LOGIN_APP_CLIENT_SECRET"),
    "sender": ("AZURE_MAIL_SENDER", "AZURE_EMAIL"),
}


def _first_set(names):
    """First non-empty value among ``names``, else ""."""
    for name in names:
        value = _setting(name)
        if value:
            return value
    return ""


def mail_config():
    """Current mail settings, resolved across the accepted env spellings."""
    config = {key: _first_set(names) for key, names in _SETTING_SOURCES.items()}
    config["enabled"] = (
        _setting("AZURE_MAIL_ENABLED", "true").lower() not in {"0", "false", "no", "off"}
    )
    return config


def is_configured(configuration=None):
    """Whether a real send can be attempted right now."""
    cfg = mail_config() if configuration is None else configuration
    return bool(
        cfg["enabled"]
        and cfg["tenant_id"]
        and cfg["client_id"]
        and cfg["client_secret"]
        and cfg["sender"]
    )


def missing_settings():
    """Which required settings are absent — surfaced by the health endpoint.

    Names both accepted spellings, so an operator reading the system-status page
    can set either without having to consult the source to learn the other
    exists. Values are never included: this list is published by an endpoint.
    """
    cfg = mail_config()
    return [
        " or ".join(names)
        for key, names in _SETTING_SOURCES.items()
        if not cfg[key]
    ]
