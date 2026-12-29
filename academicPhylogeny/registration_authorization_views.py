import logging

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.mixins import LoginRequiredMixin
from django.shortcuts import redirect
from django.urls import reverse
from django.views import View
from django.views.generic import FormView, TemplateView

from academicPhylogeny.change_email import change_email, email_taken, make_token, read_token, send_confirmation
from academicPhylogeny.forms import ChangeEmailForm, UserCreateForm

logger = logging.getLogger(__name__)

class LoginView(auth_views.LoginView):
    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["userCreateForm"] = UserCreateForm()
        return context

class PasswordResetView(auth_views.PasswordResetView):
    success_url = "/password_reset_email_sent/"

class PasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    post_reset_login = True


class PasswordResetEmailSent(TemplateView):
    template_name = "password_reset_email_sent.html"

class PasswordResetCompleteView(auth_views.PasswordResetCompleteView):
    pass

class LogoutView(auth_views.LogoutView):
    next_page="/"


class ChangeEmailView(LoginRequiredMixin, FormView):
    template_name = "change_email.html"
    form_class = ChangeEmailForm

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), "user": self.request.user}

    def form_valid(self, form):
        user, new_email = self.request.user, form.cleaned_data["new_email"]
        link = self.request.build_absolute_uri(reverse("change_email_link", args=[make_token(user, new_email)]))
        try:
            send_confirmation(user, new_email, link)
        except Exception:
            logger.exception("Could not send the change of email link for user %s", user.pk)
            form.add_error(None, "We couldn't send the confirmation email. Please try again later.")
            return self.form_invalid(form)
        messages.success(self.request, "Almost done! We sent a link to %s. Open it within 24 hours to confirm "
                                       "the change." % new_email)
        return redirect("change_email")


class ChangeEmailLinkView(View):
    """Move the token from the link into the session, to keep it out of the
    address of the page, which the analytics script reports."""

    def get(self, request, token):
        request.session["change_email_token"] = token
        return redirect("change_email_confirm")


class ChangeEmailConfirmView(LoginRequiredMixin, TemplateView):
    """Ask for a click, because some mail scanners open every link in an email."""
    template_name = "change_email_confirm.html"

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            self.new_email = read_token(request.session.get("change_email_token", ""), request.user)
            if self.new_email is None:
                return self.give_up("That link has expired, was already used, or belongs to another account. "
                                    "You can ask for a new one here.")
            if email_taken(self.new_email, request.user):
                return self.give_up("That email address is already associated with a user account.")
        return super().dispatch(request, *args, **kwargs)

    def give_up(self, message):
        self.request.session.pop("change_email_token", None)
        messages.error(self.request, message)
        return redirect("change_email")

    def get_context_data(self, **kwargs):
        return super().get_context_data(new_email=self.new_email, **kwargs)

    def post(self, request):
        change_email(request.user, self.new_email)
        del request.session["change_email_token"]
        messages.success(request, "Your email address has been changed.")
        return redirect("change_email")
