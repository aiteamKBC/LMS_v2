from django.urls import path

from . import views
from . import feedback_findings
from . import hub_views
from .video.views import endpoint as video_endpoint
from .quality_stream.views import endpoint as quality_stream_endpoint
from .quality_stream.studio_views import endpoint as quality_studio_endpoint
from .quality_stream.meeting_feed import meetings as quality_meeting_feed


urlpatterns = [
    path("hub/meetings/feed/", quality_meeting_feed, name="quality-hub-meetings"),
    path("hub/video/studio/<str:action>/", quality_studio_endpoint, name="quality-hub-studio"),
    path("hub/video/bunny/<str:action>/", quality_stream_endpoint, name="quality-hub-bunny"),
    path("hub/video/<str:action>/", video_endpoint, name="quality-hub-video"),
    path("hub/<str:source>/", hub_views.hub, name="quality-hub-source"),
    path("feedback-findings/", feedback_findings.feedback_findings, name="feedback-findings"),
    path("feedback-findings/<int:response_id>/", feedback_findings.feedback_finding_detail, name="feedback-finding-detail"),
    path("deep-dive/records/", views.deep_dive_records, name="deep-dive-records"),
    path("deep-dive/records/summary/", views.deep_dive_record_summaries, name="deep-dive-record-summaries"),
    path("deep-dive/import/", views.deep_dive_import, name="deep-dive-import"),
    path("deep-dive/sync/", views.deep_dive_sync, name="deep-dive-sync"),
    path("deep-dive/records/<uuid:record_id>/", views.deep_dive_record_detail, name="deep-dive-record-detail"),
    path("deep-dive/records/<uuid:record_id>/ilr/", views.deep_dive_ilr_contact, name="deep-dive-ilr-contact"),
]

