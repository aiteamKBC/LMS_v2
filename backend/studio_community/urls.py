from django.urls import path
from . import views

urlpatterns = [
    path('', views.bootstrap), path('join/', views.join), path('profile/', views.profile),
    path('members/', views.members), path('conversations/', views.conversations),
    path('photos/<int:learner_id>/', views.photo),
    path('conversations/<uuid:conversation_id>/messages/', views.messages),
    path('conversations/<uuid:conversation_id>/read/', views.read),
    path('conversations/<uuid:conversation_id>/messages/<int:message_id>/report/', views.report),
]
