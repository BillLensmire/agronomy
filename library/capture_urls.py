from django.urls import path

from . import views

urlpatterns = [
    path("", views.capture_popup, name="capture"),
    path("save/", views.capture_save, name="capture_save"),
    path("bookmarklet/", views.bookmarklet, name="bookmarklet"),
]
