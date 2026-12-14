from django.urls import path

from . import views

urlpatterns = [
    path("", views.main, name="library"),
    path("add/", views.add, name="library_add"),
    path("note/", views.new_note, name="library_note"),
    path("item/<int:pk>/save/", views.save, name="library_save"),
    path("item/<int:pk>/pin/", views.pin, name="library_pin"),
    path("item/<int:pk>/delete/", views.delete, name="library_delete"),
    path("item/<int:pk>/reprocess/", views.reprocess, name="library_reprocess"),
    path("item/<int:pk>/copy/", views.copy_to_farm, name="library_copy"),
    path("item/<int:pk>/suggest/", views.suggest, name="library_suggest"),
]
