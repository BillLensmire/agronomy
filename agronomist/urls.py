from django.urls import path

from . import views

urlpatterns = [
    path("", views.home, name="agronomist"),
    path("chat/new/", views.chat_new, name="ai_chat_new"),
    path("chat/<int:pk>/", views.chat_detail, name="ai_chat"),
    path("chat/<int:pk>/m/<int:mid>/retry/", views.chat_retry, name="ai_chat_retry"),
    path("chat/<int:pk>/draft/<int:did>/save/", views.draft_save, name="ai_draft_save"),
    path("chat/<int:pk>/draft/<int:did>/discard/", views.draft_discard, name="ai_draft_discard"),
    path("chat/<int:pk>/m/<int:mid>/note/", views.chat_save_answer, name="ai_chat_note"),
    path("chat/<int:pk>/share/", views.chat_share, name="ai_chat_share"),
    path("chat/<int:pk>/delete/", views.chat_delete, name="ai_chat_delete"),
    path("chat/<int:pk>/plan/", views.chat_to_plan, name="ai_chat_plan"),
    path("plan/", views.plan_new, name="ai_plan_new"),
    path("proposals/", views.proposals, name="ai_proposals"),
    path("proposals/<int:pk>/", views.proposal_detail, name="ai_proposal"),
    path("proposals/<int:pk>/apply/", views.proposal_apply, name="ai_proposal_apply"),
    path("proposals/<int:pk>/discard/", views.proposal_discard, name="ai_proposal_discard"),
    path("proposals/<int:pk>/retry/", views.proposal_retry, name="ai_proposal_retry"),
    path("proposals/<int:pk>/delete/", views.proposal_delete, name="ai_proposal_delete"),
    path("lab/test/<int:test_pk>/", views.lab_interpret, name="ai_lab_interpret"),
    path("lab/<int:pk>/", views.lab_detail, name="ai_lab"),
    path("lab/<int:pk>/retry/", views.lab_retry, name="ai_lab_retry"),
    path("photos/new/", views.photo_new, name="ai_photo_new"),
    path("photos/<int:pk>/", views.photo_detail, name="ai_photo"),
    path("photos/<int:pk>/observe/", views.photo_observe, name="ai_photo_observe"),
    path("photos/<int:pk>/retry/", views.photo_retry, name="ai_photo_retry"),
    path("usage/", views.usage, name="ai_usage"),
]
