from django.contrib.auth import views as auth_views
from django.urls import path

from . import views

urlpatterns = [
    path("login/", views.login_request, name="login"),
    path("login/code/", views.login_code, name="login_code"),
    path("signin/<str:token>/", views.signin, name="signin"),
    path("username/", views.choose_username, name="choose_username"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("email/change/", views.email_change, name="email_change"),
    path("email/confirm/<str:token>/", views.email_confirm, name="email_confirm"),
    path("invite/<str:token>/", views.accept_invite, name="accept_invite"),
    path("profile/", views.profile, name="profile"),
    path("push/subscribe/", views.push_subscribe, name="push_subscribe"),
    path("push/unsubscribe/", views.push_unsubscribe, name="push_unsubscribe"),
    path("push/test/", views.push_test, name="push_test"),
    path("farms/new/", views.farm_new, name="farm_new"),
]

farm_urlpatterns = [
    path("settings/", views.farm_settings, name="farm_settings"),
    path("members/", views.members, name="members"),
    path("audit/", views.audit_log, name="audit_log"),
    path("members/<int:pk>/", views.member_update, name="member_update"),
    path("invites/<int:pk>/", views.invite_update, name="invite_update"),
    path("invites/<int:pk>/send/", views.invite_send, name="invite_send"),
    path("invites/<int:pk>/link/", views.invite_link, name="invite_link"),
    path("invites/<int:pk>/cancel/", views.invite_cancel, name="invite_cancel"),
]
