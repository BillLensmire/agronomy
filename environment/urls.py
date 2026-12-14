from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="weather"),
    path("refresh/", views.refresh, name="weather_refresh"),
    path("sensors/new/", views.device_edit, name="device_new"),
    path("sensors/<int:pk>/", views.device_detail, name="device"),
    path("sensors/<int:pk>/edit/", views.device_edit, name="device_edit"),
    path("sensors/<int:pk>/token/", views.device_token, name="device_token"),
    path("sensors/<int:pk>/delete/", views.device_delete, name="device_delete"),
    *views.MANUAL.urls(),
]
