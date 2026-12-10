#!/bin/sh
# Container start-up (AWS ECS). Files the app expects on disk can't be mounted
# on Fargate, so they arrive base64-encoded in a setting from Secrets Manager
# and are written here, private to the app user, before Uvicorn starts.
set -eu

# YouTube-only Netscape cookies file for video imports (curriculum_api/youtube_download.py)
if [ -n "${YOUTUBE_COOKIES_B64:-}" ] && [ -z "${YOUTUBE_COOKIES_FILE:-}" ]; then
    umask 077
    mkdir -p /tmp/lms-secrets
    printf '%s' "$YOUTUBE_COOKIES_B64" | base64 -d > /tmp/lms-secrets/youtube-cookies.txt
    chmod 600 /tmp/lms-secrets/youtube-cookies.txt
    export YOUTUBE_COOKIES_FILE=/tmp/lms-secrets/youtube-cookies.txt
fi
unset YOUTUBE_COOKIES_B64

# Web server only: once, in the background, log whether this release's
# migrations are applied (PENDING_MIGRATIONS -> CloudWatch alarm). Read-only;
# never delays start-up. MIGRATION_REPORT=off disables it.
case "$*" in
    *uvicorn*|*config.serve*)
        if [ "${MIGRATION_REPORT:-on}" != "off" ]; then
            (sleep 20; python manage.py report_pending_migrations || true) &
        fi
        ;;
esac

# Request tracing (OTEL_ENABLED=true, set per service in Terraform tracing.tf):
# start the web server under OpenTelemetry. Its worker processes inherit the
# setup through the environment. Other commands (session worker, manage.py)
# are never traced. The Django instrumentation reads the settings before
# config/asgi.py runs; without DJANGO_SETTINGS_MODULE it falls back to empty
# settings and every worker fails to start ("... isn't in INSTALLED_APPS").
if [ "${OTEL_ENABLED:-false}" = "true" ]; then
    case "$*" in
        *uvicorn*|*config.serve*)
            export DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-config.settings}"
            set -- opentelemetry-instrument "$@"
            ;;
    esac
fi

exec "$@"
