"""Write and send Bluesky posts that feature people who claimed their profile."""

import io
from datetime import datetime, timezone

import requests
from django.db.models import F, Q
from django.utils.text import get_text_list
from PIL import Image, ImageOps

from .models import PhD, socialMediaPosts

SITE = "https://www.bioanthtree.org"
# Lets Simple Analytics count the visits that come from these posts
UTM = "?utm_source=bluesky&utm_medium=social&utm_campaign=featured_profile"
API = "https://bsky.social/xrpc/"
MAX_POST_LENGTH = 300
MAX_IMAGE_BYTES = 1_000_000


def people_to_feature():
    """People with an approved claim who haven't opted out, been blocked by an
    admin or been posted before.

    Those with a profile photo come first, then the longest-standing profiles.
    """
    already_posted = socialMediaPosts.objects.filter(bluesky=True).values("PhD")
    return (PhD.objects
            .filter(validated=True, never_post_to_bluesky=False,
                    userprofile__moderator_approved=True, userprofile__feature_on_bluesky=True)
            .exclude(pk__in=already_posted)
            .select_related("school", "userprofile__userprofilepicture")
            .annotate(no_photo=Q(userprofile__userprofilepicture__isnull=True))
            .order_by("no_photo", "userprofile__pk"))


def full_name(person):
    return " ".join(str(person).split())


def write_post(person):
    text = "%s completed a PhD" % full_name(person)
    if person.school.name != "Unknown":
        article = "the " if person.school.name.startswith("University of") else ""
        text += " at %s%s" % (article, person.school.name)
    if person.year:
        text += " in %d" % person.year

    advisors = person.advisor.filter(validated=True)
    if any(advisor.never_post_to_bluesky for advisor in advisors):
        advisors = []  # naming only the others would be inaccurate
    advised_by = ", advised by " + get_text_list([full_name(a) for a in advisors], "and") if advisors else ""

    # Drop details, least important first, if the post would be too long
    versions = [text + advised_by + "." + students for students in describe_students(person)]
    for post in versions + [text + advised_by + ".", text + "."]:
        if len(post) <= MAX_POST_LENGTH:
            return post
    return post[:MAX_POST_LENGTH - 3] + "..."


def describe_students(person):
    """Sentences about a person's students, from naming them all to naming none."""
    students = PhD.objects.filter(advisor=person, validated=True).order_by(F("year").asc(nulls_last=True), "lastName")
    if not students:
        return []
    names = [full_name(student) for student in students if not student.never_post_to_bluesky]
    count = " %s has advised %d PhD%s in our database" % (
        person.lastName.strip(), len(students), "" if len(students) == 1 else "s")
    sentences = []
    for n in range(len(names), 0, -1):
        joiner = ": " if n == len(students) else ", including "
        sentences.append(count + joiner + get_text_list(names[:n], "and") + ".")
    return sentences + [count + "."]


def profile_url(person):
    return SITE + person.get_absolute_url() + UTM


def preview_image(person):
    """The person's own profile photo as a JPEG for the link card, or None."""
    picture = getattr(person.userprofile, "userprofilepicture", None)
    if picture is None:
        return None
    try:
        with Image.open(picture.photo.path) as photo:
            # Pad to the card's shape, so Bluesky doesn't crop the person's head
            card = ImageOps.pad(ImageOps.exif_transpose(photo).convert("RGB"), (1200, 630), color="white")
    except OSError:  # missing or unreadable file
        return None
    data = io.BytesIO()
    card.save(data, "JPEG", quality=85)
    return data.getvalue() if data.tell() <= MAX_IMAGE_BYTES else None


def call_api(method, token=None, **kwargs):
    headers = kwargs.pop("headers", {})
    if token:
        headers["Authorization"] = "Bearer " + token
    response = requests.post(API + method, headers=headers, timeout=30, **kwargs)
    response.raise_for_status()
    return response.json()


def send_post(person, handle, app_password):
    """Post about a person and record it, so they aren't featured twice."""
    session = call_api("com.atproto.server.createSession",
                       json={"identifier": handle, "password": app_password})
    token = session["accessJwt"]

    card = {
        "uri": profile_url(person),
        "title": "%s, PhD" % full_name(person),
        "description": "Academic Phylogeny of Biological Anthropology",
    }
    image = preview_image(person)
    if image:
        card["thumb"] = call_api("com.atproto.repo.uploadBlob", token, data=image,
                                 headers={"Content-Type": "image/jpeg"})["blob"]

    call_api("com.atproto.repo.createRecord", token, json={
        "repo": session["did"],
        "collection": "app.bsky.feed.post",
        "record": {
            "$type": "app.bsky.feed.post",
            "text": write_post(person),
            "createdAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "langs": ["en"],
            "embed": {"$type": "app.bsky.embed.external", "external": card},
        },
    })
    socialMediaPosts.objects.create(PhD=person, facebook=False, twitter=False, bluesky=True)
