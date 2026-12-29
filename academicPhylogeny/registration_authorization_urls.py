from django.urls import path

from academicPhylogeny.registration_authorization_views import (
    ChangeEmailConfirmView, ChangeEmailLinkView, ChangeEmailView,
    LoginView, LogoutView, PasswordResetCompleteView, PasswordResetConfirmView,
    PasswordResetEmailSent, PasswordResetView,
)

urlpatterns = [
    path("login/", LoginView.as_view(), name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("password_reset/", PasswordResetView.as_view()),
    path("password_reset/<uidb64>/<token>/", PasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("password_reset_complete/", PasswordResetCompleteView.as_view(), name="password_reset_complete"),
    path("password_reset_email_sent/", PasswordResetEmailSent.as_view(), name="password_reset_email_sent"),
    path("change_email/", ChangeEmailView.as_view(), name="change_email"),
    path("change_email/confirm/", ChangeEmailConfirmView.as_view(), name="change_email_confirm"),
    path("change_email/<str:token>/", ChangeEmailLinkView.as_view(), name="change_email_link"),
]
