from django.urls import path
from ...attendance.api.qr_attendance import attendance

urlpatterns = [path('', attendance, name='qr-attendance')]
