from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="alerts"),
    path("rules/new/", views.rule_new, name="rule_new"),
    path("rules/<int:pk>/", views.rule_edit, name="rule_edit"),
    path("rules/<int:pk>/delete/", views.rule_delete, name="rule_delete"),
    path("run/", views.run_now, name="alerts_run"),
    path("a/<int:pk>/", views.alert_status, name="alert_status"),
    path("rotation/", views.rotation_page, name="rotation"),
]
