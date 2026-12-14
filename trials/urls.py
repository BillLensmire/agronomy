from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="trials"),
    path("new/", views.hypothesis_new, name="hypothesis_new"),
    path("h/<int:pk>/", views.hypothesis_detail, name="hypothesis"),
    path("h/<int:pk>/save/", views.hypothesis_save, name="hypothesis_save"),
    path("h/<int:pk>/delete/", views.hypothesis_delete, name="hypothesis_delete"),
    path("h/<int:pk>/trial/new/", views.trial_new, name="trial_new"),
    path("t/<int:pk>/", views.trial_detail, name="trial"),
    path("t/<int:pk>/save/", views.trial_save, name="trial_save"),
    path("t/<int:pk>/conclude/", views.trial_conclude, name="trial_conclude"),
    path("t/<int:pk>/delete/", views.trial_delete, name="trial_delete"),
    path("recs/", views.recs, name="recommendations"),
    path("recs/new/", views.rec_new, name="rec_new"),
    path("recs/<int:pk>/feedback/", views.rec_feedback, name="rec_feedback"),
    path("recs/<int:pk>/status/", views.rec_status, name="rec_status"),
    path("recs/<int:pk>/delete/", views.rec_delete, name="rec_delete"),
    path("seasons/", views.seasons, name="seasons"),
]
