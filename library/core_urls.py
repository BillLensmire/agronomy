from django.urls import path

from . import views

urlpatterns = [
    path("suggestions/", views.suggestions, name="suggestions"),
    path("suggestions/<int:pk>/", views.review, name="suggestion_review"),
]
