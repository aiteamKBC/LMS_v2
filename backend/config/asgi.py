"""
ASGI config for config project.

It exposes the ASGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/howto/deployment/asgi/
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')

django_application = get_asgi_application()

from channels.routing import ProtocolTypeRouter

from curriculum_api.country_calendar_scheduler import CountryCalendarASGI
from config.health import with_health_check
from config.bulkhead import with_bulkhead
from config.request_time_limit import with_request_time_limit
from config.load_metric import with_load_metric
from curriculum_api.session_sync_runtime import SessionSyncASGI
from learner_api.catchup_reminders import CatchupReminderASGI
from learner_api.monthly_actual_scheduler import MonthlyActualASGI
from engagement_api.quality_ticket_runtime import FeedbackQualityASGI
from coach_api.monthly_effectiveness_scheduler import MonthlyEffectivenessASGI
from curriculum_api.module_collaboration_consumer import ModuleCollaborationASGI
from learner_api.voice_live import VoiceLiveASGI


async def websocket_not_found(_scope, _receive, send):
    """Close WebSocket paths not owned by Module Collaboration."""
    await send({'type': 'websocket.close', 'code': 4404})


# Outermost: requests in progress, reported for auto scaling
# (config/load_metric.py; health checks start it but aren't counted).
# Next: /health/ answers for the load balancer before Django, host
# validation or the scheduler wrappers run (see config/health.py).
# Inside it: the per-API bulkhead of the shared services (config/bulkhead.py;
# off unless BULKHEAD_LIMITS is set).
# Inside that: a 504 for HTTP requests that pass REQUEST_TIME_LIMIT_SECONDS
# before their response starts (config/request_time_limit.py; off by default).
application = with_load_metric(with_health_check(with_bulkhead(with_request_time_limit(ProtocolTypeRouter(
    {
        'http': MonthlyEffectivenessASGI(FeedbackQualityASGI(CountryCalendarASGI(
            MonthlyActualASGI(CatchupReminderASGI(SessionSyncASGI(django_application)))))),
        'websocket': VoiceLiveASGI(ModuleCollaborationASGI(websocket_not_found)),
    }
)))))
