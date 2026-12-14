from django.urls import include, path

from . import board_views as bv
from . import views

planner_patterns = [
    path("", bv.all_board, name="planner"),
    path("b/<str:area>/", bv.board, name="board"),
    path("mine/", bv.my_tasks, name="my_tasks"),
    path("digest/", bv.digest_pref, name="digest_pref"),
    path("calendar/", bv.calendar_view, name="planner_calendar"),
    path("templates/", bv.templates, name="planner_templates"),
    path("templates/<int:pk>/subscribe/", bv.template_subscribe, name="template_subscribe"),
    path("cards/add/", bv.board_add, name="card_add"),
    path("cards/<int:pk>/move/", bv.move_card, name="card_move"),
    path("crop-windows/", bv.crop_windows, name="crop_windows"),
    *bv.TEMPLATES.urls(),
    *bv.BOARDS.urls(),
]

urlpatterns = [
    path("reminders/", views.reminder_list, name="reminders"),
    path("reminders/add/", views.quick_add, name="reminder_quick_add"),
    path("reminders/new/", views.edit, name="reminder_new"),
    path("reminders/import/", views.import_ics, name="reminder_import"),
    path("reminders/<int:pk>/edit/", views.edit, name="reminder_edit"),
    path("reminders/<int:pk>/delete/", views.delete, name="reminder_delete"),
    path("reminders/<int:pk>/toggle/", views.toggle, name="reminder_toggle"),
    path("reminders/<int:pk>/move/", views.move, name="reminder_move"),
    path("planner/", include(planner_patterns)),
]
