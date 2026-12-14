from django.urls import path

from . import views

urlpatterns = [
    path("", views.main, name="knowledge"),
    path("new/", views.new, name="claim_new"),
    path("<int:pk>/save/", views.save, name="claim_save"),
    path("<int:pk>/accept/", views.accept, name="claim_accept"),
    path("<int:pk>/accept-ai/", views.accept_ai, name="claim_accept_ai"),
    path("<int:pk>/delete/", views.delete, name="claim_delete"),
    path("<int:pk>/copy/", views.copy, name="claim_copy"),
    path("<int:pk>/source/", views.add_source, name="claim_add_source"),
    path("<int:pk>/source/<int:sid>/remove/", views.remove_source, name="claim_remove_source"),
    path("<int:pk>/link/", views.add_link, name="claim_add_link"),
    path("<int:pk>/link/<int:lid>/remove/", views.remove_link, name="claim_remove_link"),
    path("extract/<int:item_pk>/", views.extract, name="claims_extract"),
    path("accept-all/<int:item_pk>/", views.accept_all, name="claims_accept_all"),
]
