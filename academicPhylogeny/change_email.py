"""Change the email address on a user account.

The new address is kept in a signed link, not the database. Nothing changes until
the owner opens the link sent to the new address, logged in, and confirms.
"""
import hashlib
import logging

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.core import signing
from django.core.mail import EmailMessage
from django.utils.crypto import constant_time_compare, salted_hmac

logger = logging.getLogger(__name__)

LINK_LIFETIME = 24 * 60 * 60  # seconds
SALT = "academicPhylogeny.change_email"


def email_taken(email, user):
    return User.objects.filter(email__iexact=email).exclude(pk=user.pk).exists()


def account_state(user):
    # Changing the email or password changes this, so older links stop working
    return salted_hmac(SALT, user.email + user.password).hexdigest()


def make_token(user, new_email):
    return signing.dumps({"user": user.pk, "email": new_email, "state": account_state(user)}, salt=SALT)


def read_token(token, user):
    """The new address, or None if the link is invalid, expired, used or someone else's."""
    try:
        data = signing.loads(token, salt=SALT, max_age=LINK_LIFETIME)
    except signing.BadSignature:  # includes expired links
        return None
    if data["user"] != user.pk or not constant_time_compare(data["state"], account_state(user)):
        return None
    return data["email"]


def send_confirmation(user, new_email, link):
    EmailMessage(
        subject="Confirm your new email address for bioanthtree.org",
        body="Hi %s,\n\nTo use this address for your bioanthtree.org account, open this link and confirm:\n\n%s\n\n"
             "The link works for 24 hours, and you need to be logged in. If you didn't ask for this, "
             "you can ignore this email and nothing will change.\n\nThe team at bioanthtree.org" % (user.username, link),
        to=[new_email],
        reply_to=["bioanthtree@gmail.com"],
    ).send()


def change_email(user, new_email):
    old_email = user.email
    user.email = new_email
    user.save(update_fields=["email"])
    # The change is made, so log any problem with these and carry on
    try:
        update_mailchimp(user, old_email, new_email)
    except requests.RequestException:
        logger.exception("Could not update the Mailchimp address of user %s", user.pk)
    try:
        notify_old_address(user, old_email)
    except Exception:
        logger.exception("Could not tell user %s's old address about the change", user.pk)


def update_mailchimp(user, old_email, new_email):
    if not settings.MAILCHIMP_URL or not old_email:
        return
    # Mailchimp identifies a list member by the MD5 of their lowercase address
    member = hashlib.md5(old_email.lower().encode()).hexdigest()
    response = requests.patch("%s/%s" % (settings.MAILCHIMP_URL.rstrip("/"), member),
                              auth=("physphylo", settings.MAILCHIMP_API_KEY),
                              json={"email_address": new_email}, timeout=10)
    if response.status_code == 404:
        logger.warning("Could not update the Mailchimp address of user %s: "
                       "their old address isn't on the mailing list", user.pk)
    elif not response.ok:
        # the body says why, such as the new address already being on the list
        logger.error("Could not update the Mailchimp address of user %s: %s %s",
                     user.pk, response.status_code, response.text[:1000])


def notify_old_address(user, old_email):
    if not old_email:
        return
    EmailMessage(
        subject="Your bioanthtree.org email address was changed",
        body="Hi %s,\n\nThe email address on your bioanthtree.org account was just changed, "
             "so we will no longer use this one.\n\nIf this wasn't you, please reply to this email.\n\n"
             "The team at bioanthtree.org" % user.username,
        to=[old_email],
        reply_to=["bioanthtree@gmail.com"],
    ).send()
