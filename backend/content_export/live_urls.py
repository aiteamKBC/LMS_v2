from django.urls import path

from .live import export

urlpatterns = [
    path("capabilities", export, {"operation": "capabilities"}),
    path("catalogue", export, {"operation": "catalogue"}),
    path("modules/<str:module_id>/outline", export, {"operation": "outline"}),
    path(
        "modules/<str:module_id>/components/<str:component_id>",
        export,
        {"operation": "activity"},
    ),
    path("modules/<str:module_id>/media", export, {"operation": "media"}),
]
