import json
import logging
import re
from datetime import datetime

import requests
from django.conf import settings
from django.contrib.auth.models import User
from django.core.mail import EmailMessage, send_mail
from django.db import models
from django.urls import reverse

logger = logging.getLogger(__name__)


class frequently_asked_question(models.Model):
    heading = models.CharField(max_length=50)
    displayOrder = models.IntegerField()
    text = models.TextField(max_length=2000, verbose_name="HTML text")
    published = models.BooleanField(default=False)

    def __str__(self):
        return self.heading

    class Meta:
        ordering = ["displayOrder"]
        verbose_name = "Frequently Asked Question"


class school(models.Model):
    name = models.CharField(max_length=100, unique=True)

    def __str__(self):
        return self.name

    class Meta:
        db_table = "school"
        ordering = ["name"]


class specialization(models.Model):
    name = models.CharField(max_length=100)

    def __str__(self):
        return self.name

    class Meta:
        ordering = ["name"]


class PhD(models.Model):
    firstName = models.CharField(max_length=100, null=True, verbose_name="First Name")
    lastName = models.CharField(max_length=100, null=True, verbose_name="Last Name")
    year = models.IntegerField(blank=True, null=True, verbose_name="Year PhD Awarded")
    school = models.ForeignKey(school, on_delete=models.CASCADE)
    advisor = models.ManyToManyField("self", blank=True, symmetrical=False)
    specialization = models.ManyToManyField(specialization, blank=True)
    URL_for_detail = models.CharField(max_length=200, null=True, blank=True)
    validated = models.BooleanField(default=False, null=True, blank=True)
    submitter_email = models.EmailField(verbose_name="Your Email Address")
    submitter_user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True,
                                       verbose_name="Submitter username")
    submitter_emailed_after_approval = models.BooleanField(default=False)
    source_of_info = models.CharField(max_length=300, verbose_name="What's the source of this info?")
    never_post_to_bluesky = models.BooleanField(
        default=False, verbose_name="Never post to Bluesky",
        help_text="Never feature this person, or name them in anyone else's post. Only admins see this.")

    def __str__(self):
        return self.firstName + " " + self.lastName

    def get_absolute_url(self):
        return reverse("PhD-detail-view", kwargs={"URL_for_detail": self.URL_for_detail})

    def save(self, *args, **kwargs):
        # keep the detail URL in sync with the name, stripping ( ) ' "
        regex = r"\(|\)|\'|\""
        self.URL_for_detail = re.sub(regex, "", (self.firstName + "_" + self.lastName).replace(" ", "_"))
        if not self.pk:  # only on first save
            try:
                profile = UserProfile.objects.get(pk=self.submitter_user.userprofile.id)
                profile.reputation_points = profile.reputation_points + 10
                profile.save()
            except (AttributeError, UserProfile.DoesNotExist):
                # no submitter_user, or the user has no profile
                pass

        # email submitter when this has been validated
        if self.validated and not self.submitter_emailed_after_approval:
            theEmail = EmailMessage(
                subject="Your submission to bioanthtree.org has been approved!",
                body="Hi there,\n\nThis is just a quick note to let you know your submission has been approved. You can see the new entry at this link - https://www.bioanthtree.org/detail/%s/\n\nThanks for contributing,\n\nThe team at bioanthtree.org" % (self.URL_for_detail,),
                from_email="admin@bioanthtree.org",
                to=[self.submitter_email],
                reply_to=["bioanthtree@gmail.com"],
            )
            theEmail.send()
            self.submitter_emailed_after_approval = True
        super().save(*args, **kwargs)

    @property
    def network_edges_formatted(self):
        arrowSettings = {"from": {"scaleFactor": 1.3}}
        edge_list = []

        for child in PhD.objects.filter(advisor=self, validated=True):
            for advisor in child.advisor.all():
                edge_list.append({"to": advisor.pk, "from": child.pk, "arrows": arrowSettings})

        for advisor in self.advisor.all():
            edge_list.append({"to": advisor.pk, "from": self.pk, "arrows": arrowSettings})
            for sibling in PhD.objects.filter(advisor=advisor, validated=True).exclude(pk=self.pk):
                edge_list.append({"to": advisor.pk, "from": sibling.pk, "arrows": arrowSettings})

        return json.dumps(edge_list)

    @property
    def network_nodes_formatted(self):
        selectedNodeColor = "#1e88e5"
        baseNodeColor = "#ffecb3"
        baseNodeColorHasNonVisibleAdvisees = "#ffca28"
        nodes = []
        node_ids = []

        nodes.append({"id": self.pk,
                      "label": " ".join((self.firstName, self.lastName)),
                      "color": selectedNodeColor,
                      "shape": "ellipse",
                      "font": {"color": "white"},
                      "size": 20})
        node_ids.append(self.pk)
        for advisor in self.advisor.all():
            if PhD.objects.filter(advisor=advisor, validated=True).count() > 0:
                color = baseNodeColorHasNonVisibleAdvisees
            else:
                color = baseNodeColor
            if advisor.pk not in node_ids:
                nodes.append({"id": advisor.pk,
                              "label": " ".join((advisor.firstName, advisor.lastName)),
                              "color": color})
                node_ids.append(advisor.pk)
            for sibling in PhD.objects.filter(advisor=advisor, validated=True).exclude(pk=self.pk):
                if PhD.objects.filter(advisor=sibling, validated=True).count() > 0:
                    color = baseNodeColorHasNonVisibleAdvisees
                else:
                    color = baseNodeColor
                if sibling.pk not in node_ids:
                    nodes.append({"id": sibling.pk,
                                  "label": " ".join((sibling.firstName, sibling.lastName)),
                                  "color": color})
                    node_ids.append(sibling.pk)

        for child in PhD.objects.filter(advisor=self, validated=True):
            if PhD.objects.filter(advisor=child, validated=True).count() > 0:
                color = baseNodeColorHasNonVisibleAdvisees
            else:
                color = baseNodeColor
            if child.pk not in node_ids:
                nodes.append({"id": child.pk,
                              "label": " ".join((child.firstName, child.lastName)),
                              "color": color})
                node_ids.append(child.pk)

        return json.dumps(nodes)

    def find_children(self, descendants):
        # pass an empty list when calling the first time
        for child in PhD.objects.filter(advisor=self, validated=True):
            descendants.append(str(child))
            child.find_children(descendants)
        return set(descendants)

    @property
    def find_root_ancestors(self):
        parents = []
        current_advisor = list(self.advisor.all())
        while current_advisor is not None:
            next_advisor = []
            for eachAdvisor in current_advisor:
                parents.append(eachAdvisor)
                next_advisor.extend(eachAdvisor.advisor.all())
            current_advisor = next_advisor or None
        # get parents that are roots for their tree
        return [parent for parent in parents if not parent.advisor.exists()]

    @property
    def get_nested_tree_dict(self):
        theDict = {"name": str(self), "children": []}
        for each in PhD.objects.filter(advisor=self, validated=True):
            theDict["children"].append(each.get_nested_tree_dict)
        if len(theDict["children"]) == 0:
            del theDict["children"]
        return theDict

    @property
    def name_for_big_tree(self):
        return str(self).replace(".", "")

    class Meta:
        db_table = "PhD"
        unique_together = (("firstName", "lastName"),)
        ordering = ["lastName"]
        verbose_name_plural = "PhDs"
        verbose_name = "PhD"


class PhDupdate(models.Model):
    PhD = models.ForeignKey(PhD, on_delete=models.CASCADE)
    moderator_approved = models.BooleanField(default=False)
    approver = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    suggested_update_fixture = models.TextField()
    submitter_email = models.EmailField(verbose_name="Your Email Address")
    submitter_user = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True,
                                       related_name="submitter_user", verbose_name="Submitter username")
    source_of_info = models.CharField(max_length=300, verbose_name="What's the source of this info?")
    date_sent = models.DateTimeField(auto_now_add=True)
    date_last_modified = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Suggested Update"
        verbose_name_plural = "Suggested Updates"

    def save(self, *args, **kwargs):
        if not self.pk:  # only on first save
            try:
                profile = UserProfile.objects.get(pk=self.submitter_user.userprofile.id)
                profile.reputation_points = profile.reputation_points + 10
                profile.save()
            except (AttributeError, UserProfile.DoesNotExist):
                # no submitter_user, or the user has no profile
                pass
        # email the submitter only when this save is the one that approves it
        already_approved = self.pk and PhDupdate.objects.filter(pk=self.pk, moderator_approved=True).exists()
        super().save(*args, **kwargs)
        if self.moderator_approved and not already_approved:
            theEmail = EmailMessage(
                subject="Your suggested update to bioanthtree.org has been approved!",
                body="Hi there,\n\nThis is just a quick note to let you know your suggested update has been approved. You can see the updated entry at this link - https://www.bioanthtree.org/detail/%s/\n\nThanks for contributing,\n\nThe team at bioanthtree.org" % (self.PhD.URL_for_detail,),
                from_email="admin@bioanthtree.org",
                to=[self.submitter_email],
                reply_to=["bioanthtree@gmail.com"],
            )
            try:
                theEmail.send()
            except Exception:
                # the approval still counts, so log the problem and carry on
                logger.exception("Could not email the submitter of suggested update %s", self.pk)


class userContact(models.Model):
    email = models.EmailField(verbose_name="Your Email Address")
    first_name = models.CharField(max_length=100, verbose_name="Your First Name")
    last_name = models.CharField(max_length=100, verbose_name="Your Last Name")
    affiliation = models.CharField(max_length=100, verbose_name="Your Institutional Affiliation")
    message = models.TextField(max_length=2000, verbose_name="Your message")
    dealt_with = models.BooleanField(default=False)
    admin_notes = models.TextField(max_length=1000)
    date_sent = models.DateTimeField(auto_now_add=True)
    date_last_modified = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("dealt_with", "-date_sent")

    def __str__(self):
        return "%s %s - (sent on %s)" % (self.first_name, self.last_name, self.date_sent.strftime("%Y-%m-%d"))

    def save(self, *args, **kwargs):
        # only on the first save
        if not self.pk:
            now = datetime.now()
            theEmail = EmailMessage(
                subject="User contact on bioanthtree.org",
                body="On %s at %s %s wrote:\n\n%s" % (now.strftime("%h %d %Y"), now.strftime("%I:%M %p"), self.email, self.message),
                from_email="do-not-reply@bioanthtree.org",
                to=["bioanthtree@gmail.com"],
                reply_to=[self.email],
            )
            theEmail.send()
        super().save(*args, **kwargs)


class UserProfile(models.Model):
    user = models.OneToOneField(to=User, on_delete=models.CASCADE)
    moderator_approved = models.BooleanField(default=False)
    alert_email_sent = models.BooleanField(default=False)
    associated_PhD = models.OneToOneField(to=PhD, on_delete=models.CASCADE)
    current_position = models.CharField(max_length=100, null=True, blank=True)
    current_affiliation = models.CharField(max_length=100, null=True, blank=True)
    reputation_points = models.IntegerField(default=10)
    research_website = models.URLField(null=True, blank=True)
    research_blurb = models.TextField(max_length=2000, verbose_name="Describe your research program (2000 characters max)", null=True, blank=True)
    feature_on_bluesky = models.BooleanField(default=True, verbose_name="You may feature my profile and photo on your Bluesky account")

    def __str__(self):
        return "%s = %s" % (self.user, self.associated_PhD.firstName + " " + self.associated_PhD.lastName)

    def user_email(self):
        return self.user.email

    def save(self, *args, **kwargs):
        # send email when moderator has approved the user profile
        if self.moderator_approved and not self.alert_email_sent:
            self.alert_email_sent = True
            auth = ("physphylo", settings.MAILCHIMP_API_KEY)
            post_url = "https://us16.api.mailchimp.com/3.0/automations/c83a95694a/emails/9062c6526d/queue"
            data = {"email_address": self.user.email}
            r = requests.post(post_url, auth=auth, json=data, timeout=10)
            if r.status_code != 204:
                mess = "Trying to add %s to mailchimp automation queue post moderator admin of user profile\n" % (self.user.email,)
                mess += r.text
                send_mail(subject="physphylo error profile validation mailchimp email",
                          message=mess,
                          from_email="do-not-reply@bioanthtree.org",
                          recipient_list=("bioanthtree@gmail.com",))
        super().save(*args, **kwargs)


class socialMediaPosts(models.Model):
    # Record of posts. facebook and twitter are history, from the removed
    # post2social command; post_to_bluesky sets bluesky.
    PhD = models.ForeignKey(PhD, on_delete=models.CASCADE)
    date_posted = models.DateTimeField(auto_now_add=True)
    facebook = models.BooleanField(default=True)
    twitter = models.BooleanField(default=True)
    bluesky = models.BooleanField(default=False)

    def __str__(self):
        return str(self.PhD) + " " + str(self.date_posted.date())

    class Meta:
        verbose_name_plural = "social media posts"
        verbose_name = "social media post"


def make_thumbnail(filename):
    from PIL import Image
    size = (1800, 1800)
    pic = Image.open(filename).convert("RGB")
    pic.thumbnail(size, Image.LANCZOS)
    pic.save(filename + ".THUMBNAIL", "JPEG")


class UserProfilePicture(models.Model):
    photo = models.ImageField()
    associated_UserProfile = models.OneToOneField(UserProfile, on_delete=models.CASCADE)

    class Meta:
        verbose_name_plural = "User Profile Pictures"
        verbose_name = "User Profile Picture"

    def __str__(self):
        phd = self.associated_UserProfile.associated_PhD
        return phd.firstName + " " + phd.lastName

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        make_thumbnail(self.photo.path)


class LegacyPicture(models.Model):
    # pictures uploaded by Admins, not by users
    photo = models.ImageField()
    associated_PhD = models.OneToOneField(PhD, on_delete=models.CASCADE)

    def __str__(self):
        return self.associated_PhD.firstName + " " + self.associated_PhD.lastName

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        make_thumbnail(self.photo.path)


class QuizRound(models.Model):
    # One round of the quiz. The right answers stay here on the server; the
    # player's session only holds the round's id. Rounds that never make it to
    # the leaderboard are deleted after a day (see quiz_views.py).
    questions = models.JSONField()  # built by quiz.build_round()
    answers = models.JSONField(default=list)  # the option chosen for each question so far
    current = models.PositiveSmallIntegerField(default=0)  # how many questions have been answered
    question_shown_at = models.DateTimeField(null=True)  # empty while the last answer is being reviewed
    score = models.PositiveSmallIntegerField(default=0)
    milliseconds = models.PositiveIntegerField(default=0, verbose_name="Time taken (ms)")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, verbose_name="Finished")
    name = models.CharField(max_length=20, blank=True)
    hidden = models.BooleanField(default=False, help_text="Hidden entries don't appear on the leaderboard.")

    class Meta:
        verbose_name = "Quiz leaderboard entry"
        verbose_name_plural = "Quiz leaderboard entries"
        ordering = ["-score", "milliseconds", "finished_at", "pk"]
        indexes = [models.Index(fields=["-score", "milliseconds"], name="quiz_leaderboard")]

    def __str__(self):
        return "%s: %d in %s" % (self.name or "No name", self.score, self.time_taken)

    @property
    def time_taken(self):
        minutes, seconds = divmod(self.milliseconds / 1000, 60)
        return "%d:%04.1f" % (minutes, int(seconds * 10) / 10)

    @classmethod
    def leaderboard(cls, size=20):
        """The best round for each name, so one keen player can't fill the board."""
        best = {}
        entries = cls.objects.filter(hidden=False, finished_at__isnull=False).exclude(name="")
        for entry in entries.defer("questions", "answers").iterator(chunk_size=100):
            best.setdefault(entry.name.casefold(), entry)
            if len(best) == size:
                break
        return list(best.values())
