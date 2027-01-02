from django.urls import path

from . import safety, views

urlpatterns = [
    path('access/', views.access),
    path('session/', views.session),
    path('directory/', views.people),
    path('members/', views.group_members),
    path('photo/', views.own_photo),
    path('members/photo/', views.group_photo),
    path('photos/<uuid:photo_id>/', views.photo),
    path('realtime/', views.connect),
    path('threads/', views.threads),
    path('threads/<uuid:thread_id>/messages/', views.messages),
    path('threads/<uuid:thread_id>/read/', views.read),
    path('threads/<uuid:thread_id>/mute/', views.mute),
    path('threads/<uuid:thread_id>/favourite/', views.favourite),
    path('threads/<uuid:thread_id>/search/', views.search),
    path('messages/<int:message_id>/', views.delete),
    path('messages/<int:message_id>/reaction/', views.react),
    path('images/<uuid:image_id>/', views.image),
    path('messages/<int:message_id>/voice/', views.voice),
    path('messages/<int:message_id>/file/', views.file),
    path('messages/<int:message_id>/report/', safety.report),
    path('blocks/', safety.blocks),
    path('blocks/<int:learner_id>/', safety.unblock),
    path('reports/', safety.reports),
    path('reports/<int:report_id>/images/<uuid:image_id>/', safety.image),
    path('reports/<int:report_id>/voice/', safety.voice),
    path('reports/<int:report_id>/file/', safety.file),
    path('reports/<int:report_id>/close/', safety.close),
]
