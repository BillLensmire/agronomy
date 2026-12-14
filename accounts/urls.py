from django.contrib.auth import views as auth_views
from django.urls import path

from . import views
from .throttle import ThrottledAuthenticationForm

urlpatterns = [
    path("login/", auth_views.LoginView.as_view(template_name="accounts/login.html", authentication_form=ThrottledAuthenticationForm), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("password/change/", auth_views.PasswordChangeView.as_view(
        template_name="accounts/form_page.html", success_url="/accounts/profile/",
        extra_context={"title": "Change password"}), name="password_change"),
    path("password/reset/", auth_views.PasswordResetView.as_view(
        template_name="accounts/form_page.html", email_template_name="accounts/password_reset_email.txt",
        extra_context={"title": "Reset your password",
                       "intro": "Enter your email; we'll send a link to choose a new password."}),
         name="password_reset"),
    path("password/reset/sent/", auth_views.PasswordResetDoneView.as_view(
        template_name="accounts/message.html",
        extra_context={"title": "Check your email", "text": "If that address has an account, a reset link is on its way."}),
         name="password_reset_done"),
    path("password/reset/<uidb64>/<token>/", auth_views.PasswordResetConfirmView.as_view(
        template_name="accounts/form_page.html", extra_context={"title": "Choose a new password"}),
         name="password_reset_confirm"),
    path("password/reset/done/", auth_views.PasswordResetCompleteView.as_view(
        template_name="accounts/message.html",
        extra_context={"title": "Password changed", "text": "You can sign in now.", "link": "/accounts/login/"}),
         name="password_reset_complete"),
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
