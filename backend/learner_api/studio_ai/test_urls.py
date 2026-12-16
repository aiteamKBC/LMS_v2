from django.urls import path
from .views import chat

urlpatterns = [path('ai/<str:kind>/<int:pk>/', chat)]
