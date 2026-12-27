from django.urls import path

from .views import export

urlpatterns = [
    path(
        "modules/<str:module_id>/content",
        export,
        {"operation": "content"},
        name="evidrise-export-content",
    ),
    path(
        "modules/<str:module_id>/media",
        export,
        {"operation": "media"},
        name="evidrise-export-media",
    ),
    path(
        "capabilities",
        export,
        {"operation": "capabilities"},
        name="evidrise-export-capabilities",
    ),
    path(
        "snapshot", export, {"operation": "snapshot"}, name="evidrise-export-snapshot"
    ),
    path("changes", export, {"operation": "changes"}, name="evidrise-export-changes"),
]
