from django.urls import path

from . import views

urlpatterns = [
    path("", views.garden_home, name="garden"),
    path("log/", views.quick_log, name="quick_log"),
    path("map/", views.bed_map, name="bed_map"),
    path("map/save/", views.bed_map_save, name="bed_map_save"),
    path("trends/", views.garden_trends, name="garden_trends"),
    path("beds/<int:pk>/", views.bed_detail, name="bed_detail"),
    path("beds/bulk/", views.beds_bulk, name="beds_bulk"),
    path("beds/<int:pk>/duplicate/", views.bed_duplicate, name="bed_duplicate"),
    path("crops/calendar/", views.crop_calendar, name="crop_calendar"),
]
for crud in views.CRUDS.values():
    urlpatterns += crud.urls()
