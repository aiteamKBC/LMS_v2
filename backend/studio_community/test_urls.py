from django.urls import path, include
urlpatterns = [path('learner_api/community/', include('studio_community.urls'))]
