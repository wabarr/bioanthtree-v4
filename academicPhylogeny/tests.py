import csv
import hashlib
import io
import json
import random
import re
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.contrib.staticfiles import finders
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import CommandError, call_command
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from django.utils.html import escape

import requests

from .bluesky import MAX_POST_LENGTH, people_to_feature, write_post
from . import quiz, quiz_views
from .models import PhD, PhDupdate, QuizRound, UserProfile, school, socialMediaPosts, specialization, userContact
from .quiz_names import clean_name, validate_name


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class BaseTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.school = school.objects.create(name="Harvard")
        cls.spec = specialization.objects.create(name="Paleoanthropology")
        cls.root = PhD.objects.create(firstName="Ada", lastName="Root", year=1950, school=cls.school,
                                      validated=True, submitter_emailed_after_approval=True,
                                      submitter_email="a@b.edu", source_of_info="test")
        cls.kid = PhD.objects.create(firstName="Bo (Robert)", lastName="O'Kid", year=1980, school=cls.school,
                                     validated=True, submitter_emailed_after_approval=True,
                                     submitter_email="a@b.edu", source_of_info="test")
        cls.kid.advisor.add(cls.root)
        cls.kid.specialization.add(cls.spec)


class PhDModelTests(BaseTestCase):
    def test_url_for_detail_strips_punctuation(self):
        self.assertEqual(self.kid.URL_for_detail, "Bo_Robert_OKid")
        self.assertEqual(self.kid.get_absolute_url(), "/detail/Bo_Robert_OKid/")

    def test_str(self):
        self.assertEqual(str(self.root), "Ada Root")

    def test_network_json(self):
        nodes = json.loads(self.kid.network_nodes_formatted)
        edges = json.loads(self.kid.network_edges_formatted)
        self.assertEqual({n["id"] for n in nodes}, {self.kid.pk, self.root.pk})
        self.assertEqual(edges[0]["to"], self.root.pk)

    def test_tree_helpers(self):
        self.assertEqual(self.kid.find_root_ancestors, [self.root])
        self.assertEqual(self.root.get_nested_tree_dict, {"name": "Ada Root", "children": [{"name": "Bo (Robert) O'Kid"}]})

    def test_approval_email_sent_once(self):
        phd = PhD.objects.create(firstName="New", lastName="Person", school=self.school, validated=False,
                                 submitter_email="new@b.edu", source_of_info="test")
        self.assertEqual(len(mail.outbox), 0)
        phd.validated = True
        phd.save()
        phd.save()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["new@b.edu"])

    def test_save_with_update_fields(self):
        # Django passes kwargs to save(); the old save(self) override would crash here
        self.root.year = 1951
        self.root.save(update_fields=["year", "URL_for_detail"])
        self.root.refresh_from_db()
        self.assertEqual(self.root.year, 1951)

    def test_user_contact_sends_email(self):
        userContact.objects.create(email="c@d.edu", first_name="C", last_name="D", affiliation="X",
                                   message="hello", admin_notes="")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("hello", mail.outbox[0].body)


class PublicPageTests(BaseTestCase):
    def test_pages_render(self):
        for url in ["/", "/people/", "/FAQ/", "/about/", "/trends/", "/tree/", "/edges/", "/photos/",
                    "/missing/", "/cookie-policy/", "/submit/", "/correct/", "/thanks/",
                    "/login/", "/password_reset/", "/contact/", "/suggest_change/%d/" % self.kid.pk,
                    "/detail/Ada_Root/", "/sitemap.xml"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_detail_page_contents(self):
        response = self.client.get("/detail/Bo_Robert_OKid/")
        self.assertEqual(response.context["thePhD"], self.kid)

    def test_numeric_detail_redirect(self):
        response = self.client.get("/detail/%d/" % self.root.pk)
        self.assertRedirects(response, "/detail/Ada_Root", fetch_redirect_response=False)

    def test_people_ajax_filter(self):
        def results(**params):
            response = self.client.get("/people_ajax/", params)
            self.assertEqual(response.status_code, 200)
            return set(response.context["object_list"])

        self.assertEqual(results(school__pk=self.school.pk, year__gte=""), {self.root, self.kid})
        self.assertEqual(results(school__pk=self.school.pk + 1), set())
        self.assertEqual(results(year__gte=1960, year__lte=1990), {self.kid})
        self.assertEqual(results(specialization__pk=self.spec.pk), {self.kid})
        self.assertEqual(results(year__gte="abc"), set())

    def test_people_ajax_ignores_private_fields(self):
        everyone = {self.root, self.kid}
        for key in ["submitter_email__startswith", "submitter_user__password__startswith", "bogus"]:
            with self.subTest(key=key):
                response = self.client.get("/people_ajax/", {key: "zzzz"})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(set(response.context["object_list"]), everyone)

    def test_network_json_view(self):
        data = json.loads(self.client.get("/get_network_JSON/%d/" % self.kid.pk).content)
        self.assertIn("nodes", data)

    def test_ajax_select_lookup(self):
        response = self.client.get("/ajax_select/ajax_lookup/PhD", {"term": "ada"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([str(item["pk"]) for item in response.json()], [str(self.root.pk)])

    def test_name_lookup_matches_each_word(self):
        fred = PhD.objects.create(firstName="Fred Hines", lastName="Smith", school=self.school, validated=True,
                                  submitter_emailed_after_approval=True, submitter_email="a@b.edu",
                                  source_of_info="test")
        response = self.client.get("/ajax_select/ajax_lookup/PhD", {"term": "fred smith"})
        self.assertEqual([str(item["pk"]) for item in response.json()], [str(fred.pk)])

    def similar(self, first, last):
        response = self.client.get("/similar_people/", {"firstName": first, "lastName": last})
        self.assertEqual(response.status_code, 200)
        return [person["name"] for person in response.json()["people"]]

    def test_similar_people(self):
        for first, last, validated in [("Fred Hines", "Smith", True), ("Tanya", "Smith", True),
                                       ("Jay", "Reti", True), ("Denné", "Reed", False),
                                       ("Carel", "van Schaik", True)]:
            PhD.objects.create(firstName=first, lastName=last, school=self.school, validated=validated,
                               submitter_emailed_after_approval=True, submitter_email="a@b.edu",
                               source_of_info="test")
        self.assertEqual(self.similar("Fred", "smith"), ["Fred Hines Smith"])
        self.assertEqual(self.similar("F.", "Smith"), ["Fred Hines Smith"])
        self.assertEqual(self.similar("Joseph", "Reti"), ["Jay Reti"])  # same initial
        self.assertEqual(self.similar("Denne", "Reed"), ["Denné Reed"])  # accents, still pending
        self.assertEqual(self.similar("Carel", "van Dyke"), [])
        self.assertEqual(self.similar("Zoe", "Smith"), [])
        self.assertEqual(self.similar("", "Smith"), [])
        self.assertEqual(self.client.get("/similar_people/").json(), {"people": []})

    def add_person(self, first, last):
        return self.client.post("/submit/", {
            "firstName": first, "lastName": last, "school": self.school.pk, "advisor": "|%d|" % self.root.pk,
            "specialization": [self.spec.pk], "submitter_email": "new@b.edu", "source_of_info": "test"})

    def test_add_person(self):
        self.assertRedirects(self.add_person("New", "Person"), "/thanks/")
        self.assertFalse(PhD.objects.get(firstName="New", lastName="Person").validated)

    def test_add_person_with_existing_name(self):
        response = self.add_person("Ada", "Root")
        self.assertContains(response, "Someone with exactly this name is already in the database.")

    def test_old_add_address_redirects(self):
        self.assertRedirects(self.client.get("/submit_post_search/"), "/submit/", status_code=301)

    def test_random_redirects(self):
        self.assertEqual(self.client.get("/random/").status_code, 302)

    def test_autocomplete_display_escapes_names(self):
        evil = "<img src=x onerror=alert(1)>"
        school.objects.create(name="Evil " + evil)
        PhD.objects.create(firstName=evil, lastName="Person", school=self.school, validated=False,
                           submitter_email="x@y.edu", source_of_info="test")
        for channel, term in [("school", "Evil"), ("PhD", "Person")]:
            with self.subTest(channel=channel):
                response = self.client.get("/ajax_select/ajax_lookup/%s" % channel, {"term": term})
                body = response.content.decode()
                self.assertNotIn("<img", body)
                self.assertIn("&lt;img", body)

    def test_detail_network_data_cannot_close_script(self):
        evil = PhD.objects.create(firstName="</script><script>alert(1)</script>", lastName="Advisor",
                                  school=self.school, validated=False,
                                  submitter_email="x@y.edu", source_of_info="test")
        self.root.advisor.add(evil)
        response = self.client.get("/detail/Ada_Root/")
        self.assertNotContains(response, "<script>alert(1)")
        self.assertContains(response, '<script id="network-nodes" type="application/json">')

    def test_edges(self):
        pending = PhD.objects.create(firstName="Not", lastName="Approved", school=self.school, validated=False,
                                     submitter_email="x@y.edu", source_of_info="test")
        self.root.advisor.add(pending)
        with self.assertNumQueries(2):
            rows = {row["id"]: row for row in self.client.get("/edges/").json()}
        self.assertEqual(set(rows), {"root", self.root.pk, self.kid.pk})
        # an advisor who isn't approved yet must not appear, or the tree can't be drawn
        self.assertEqual(rows[self.root.pk]["advisor"], "root")
        self.assertEqual(rows[self.kid.pk], {"id": self.kid.pk, "name": "Bo (Robert) O'Kid",
                                             "advisor": self.root.pk, "coadvisee": False})

    def test_trends_chart_data(self):
        # Ada (1950) is before the 1960 cutoff; Harvard has fewer than 15 PhDs
        response = self.client.get("/trends/")
        self.assertEqual(response.context["phdYearChartData"], [{"label": "1980", "value": 1}])
        self.assertEqual(response.context["schoolCounts"], [])
        self.assertEqual(response.context["specializationCounts"], [{"label": "Paleoanthropology", "value": 1}])
        self.assertContains(response, '<script id="specialization-counts-data" type="application/json">')


class AuthTests(BaseTestCase):
    def setUp(self):
        self.user = User.objects.create_user("alice", "alice@uni.edu", "s3cret-Pass!")

    def test_login_and_logout_via_post(self):
        self.assertTrue(self.client.login(username="alice", password="s3cret-Pass!"))
        response = self.client.get("/")
        self.assertContains(response, 'action="/logout/"')
        response = self.client.post("/logout/")
        self.assertRedirects(response, "/", fetch_redirect_response=False)

    def test_claim_requires_login(self):
        self.assertEqual(self.client.get("/claim/").status_code, 302)
        self.client.login(username="alice", password="s3cret-Pass!")
        self.assertEqual(self.client.get("/claim/").status_code, 200)

    def test_password_reset_flow(self):
        response = self.client.post("/password_reset/", {"email": "alice@uni.edu"})
        self.assertRedirects(response, "/password_reset_email_sent/")
        self.assertEqual(len(mail.outbox), 1)
        link = next(line for line in mail.outbox[0].body.splitlines() if "/password_reset/" in line)
        path = link[link.index("/password_reset/"):].strip()
        response = self.client.get(path, follow=True)
        self.assertEqual(response.status_code, 200)

    def test_user_create_rejects_non_academic_email(self):
        response = self.client.post("/create_user/", {"username": "bob", "first_name": "B", "last_name": "C",
                                                      "email": "bob@gmail.com", "password": "x"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="bob").exists())

    def test_phdcsv_requires_permission(self):
        self.client.login(username="alice", password="s3cret-Pass!")
        self.assertEqual(self.client.get("/phdcsv/").status_code, 403)
        self.user.user_permissions.add(Permission.objects.get(codename="add_phd"))
        response = self.client.get("/phdcsv/")
        rows = list(csv.reader(io.StringIO(response.content.decode("utf-8"))))
        self.assertEqual(rows[0], ["Student", "Advisor", "Specialization", "Year", "School"])
        self.assertEqual(rows[1], ["Bo (Robert) O'Kid", "Ada Root", "Paleoanthropology", "1980", "Harvard"])

    def test_suggested_update_awards_reputation(self):
        profile = UserProfile.objects.create(user=self.user, associated_PhD=self.kid)
        PhDupdate.objects.create(PhD=self.kid, suggested_update_fixture="{}", submitter_email="alice@uni.edu",
                                 submitter_user=self.user, source_of_info="me")
        profile.refresh_from_db()
        self.assertEqual(profile.reputation_points, 20)

    def suggest_update(self):
        fixture = json.dumps({"id": self.kid.pk, "firstName": "Bo", "lastName": "Kid", "year": 1981})
        return PhDupdate.objects.create(PhD=self.kid, suggested_update_fixture=fixture,
                                        submitter_email="sam@uni.edu", source_of_info="me")

    def test_approved_correction_emails_the_submitter_once(self):
        update = self.suggest_update()
        self.assertEqual(mail.outbox, [])
        User.objects.create_superuser("boss", "boss@uni.edu", "x")
        self.client.force_login(User.objects.get(username="boss"))
        response = self.client.post("/validate/%d/" % update.pk, {
            "firstName": "Bo", "lastName": "Kid", "year": 1981, "school": self.school.pk,
            "advisor": [self.root.pk], "specialization": [self.spec.pk]})
        self.assertRedirects(response, "/validate/", fetch_redirect_response=False)
        self.assertEqual([m.to for m in mail.outbox], [["sam@uni.edu"]])
        self.assertIn("/detail/Bo_Kid/", mail.outbox[0].body)
        update.refresh_from_db()
        self.assertTrue(update.moderator_approved)
        update.save()  # such as a later edit in the admin
        self.assertEqual(len(mail.outbox), 1)

    def test_failed_correction_email_is_logged(self):
        update = self.suggest_update()
        update.moderator_approved = True
        with mock.patch("academicPhylogeny.models.EmailMessage.send", side_effect=OSError("mail server down")):
            with self.assertLogs("academicPhylogeny.models", "ERROR") as logs:
                update.save()
        self.assertIn("mail server down", logs.output[0])
        update.refresh_from_db()
        self.assertTrue(update.moderator_approved)

    def test_only_the_owner_can_edit(self):
        profile = UserProfile.objects.create(user=self.user, associated_PhD=self.kid, moderator_approved=True,
                                             alert_email_sent=True)
        User.objects.create_user("mallory", "mallory@uni.edu", "s3cret-Pass!")
        edits = {
            "/edit_profile/%d/" % profile.pk: {"current_position": "Changed"},
            "/edit/%d/" % self.kid.pk: {
                "firstName": "Changed", "lastName": "Name", "year": 1980, "school": self.school.pk,
                "advisor": "|%d|" % self.root.pk, "specialization": [self.spec.pk]},
        }

        def assert_edits(status, changed):
            for url, data in edits.items():
                with self.subTest(url=url, status=status):
                    self.assertEqual(self.client.get(url).status_code, 200)
                    self.assertEqual(self.client.post(url, data).status_code, status)
            profile.refresh_from_db()
            self.kid.refresh_from_db()
            self.assertEqual(profile.current_position == "Changed", changed)
            self.assertEqual(self.kid.firstName == "Changed", changed)

        assert_edits(403, False)  # not logged in
        self.client.login(username="mallory", password="s3cret-Pass!")
        assert_edits(403, False)  # someone else
        self.client.login(username="alice", password="s3cret-Pass!")
        UserProfile.objects.update(moderator_approved=False)
        assert_edits(403, False)  # the claim isn't approved yet
        UserProfile.objects.update(moderator_approved=True)
        assert_edits(302, True)

        # nobody has claimed this entry
        response = self.client.post("/edit/%d/" % self.root.pk, edits["/edit/%d/" % self.kid.pk])
        self.assertEqual(response.status_code, 403)

    def test_admin_pages(self):
        User.objects.create_superuser("admin", "admin@uni.edu", "admin-Pass-1")
        self.client.login(username="admin", password="admin-Pass-1")
        for url in ["/admin/", "/admin/academicPhylogeny/phd/", "/admin/academicPhylogeny/phd/%d/change/" % self.kid.pk,
                    "/admin/academicPhylogeny/userprofile/", "/admin/academicPhylogeny/usercontact/",
                    "/admin/academicPhylogeny/legacypicture/add/"]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


@override_settings(BLUESKY_HANDLE="tree.example", BLUESKY_APP_PASSWORD="app-pass")
class BlueskyTests(BaseTestCase):
    def setUp(self):
        user = User.objects.create_user("bo", "bo@uni.edu", "x")
        # alert_email_sent stops save() from calling Mailchimp
        self.profile = UserProfile.objects.create(user=user, associated_PhD=self.kid, moderator_approved=True,
                                                  alert_email_sent=True)

    def run_command(self, *args):
        out = io.StringIO()
        call_command("post_to_bluesky", *args, stdout=out)
        return out.getvalue()

    def test_only_approved_claims_that_have_not_opted_out(self):
        self.assertEqual(list(people_to_feature()), [self.kid])  # not Ada, who is unclaimed
        for field in ["moderator_approved", "feature_on_bluesky"]:
            with self.subTest(field=field):
                UserProfile.objects.update(**{field: False})
                self.assertEqual(list(people_to_feature()), [])
                UserProfile.objects.update(**{field: True})

    def test_blocked_people_are_never_featured(self):
        PhD.objects.filter(pk=self.kid.pk).update(never_post_to_bluesky=True)
        self.assertEqual(list(people_to_feature()), [])

    def test_blocked_advisors_are_never_named(self):
        other = PhD.objects.create(firstName="Cy", lastName="Other", school=self.school, validated=True,
                                   submitter_emailed_after_approval=True, submitter_email="a@b.edu",
                                   source_of_info="test")
        self.kid.advisor.add(other)
        self.assertIn("Ada Root", write_post(self.kid))
        PhD.objects.filter(pk=self.root.pk).update(never_post_to_bluesky=True)
        self.assertEqual(list(people_to_feature()), [self.kid])
        self.assertEqual(write_post(self.kid), "Bo (Robert) O'Kid completed a PhD at Harvard in 1980.")

    def add_students(self, count):
        for i in range(count):
            student = PhD.objects.create(
                firstName="Student", lastName="Number%d" % i, year=1990 + i, school=self.school, validated=True,
                submitter_emailed_after_approval=True, submitter_email="a@b.edu", source_of_info="test")
            student.advisor.add(self.root)

    def test_names_as_many_students_as_fit(self):
        self.add_students(1)
        self.assertTrue(write_post(self.root).endswith(
            " Root has advised 2 PhDs in our database: Bo (Robert) O'Kid and Student Number0."))
        PhD.objects.filter(lastName="Number0").delete()
        self.add_students(30)
        text = write_post(self.root)
        self.assertIn("advised 31 PhDs in our database, including Bo (Robert) O'Kid, Student Number0, ", text)
        self.assertRegex(text, r" and Student Number\d+\.$")  # ends on a whole name
        self.assertLessEqual(len(text), MAX_POST_LENGTH)
        self.assertGreater(len(text), MAX_POST_LENGTH - 25)

    def test_blocked_students_are_never_named(self):
        PhD.objects.filter(pk=self.kid.pk).update(never_post_to_bluesky=True)
        self.assertTrue(write_post(self.root).endswith(" Root has advised 1 PhD in our database."))
        self.add_students(1)
        self.assertTrue(write_post(self.root).endswith(
            " Root has advised 2 PhDs in our database, including Student Number0."))

    def test_only_admins_can_see_or_change_the_block(self):
        PhD.objects.filter(pk=self.kid.pk).update(never_post_to_bluesky=True)
        self.client.force_login(self.profile.user)
        edit, detail = "/edit/%d/" % self.kid.pk, "/detail/Bo_Robert_OKid/"
        for url in [edit, detail, "/suggest_change/%d/" % self.kid.pk]:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertNotIn("bluesky", response.content.decode().lower())
        response = self.client.post(edit, {
            "firstName": "Bo", "lastName": "Kid", "year": 1980, "school": self.school.pk,
            "advisor": "|%d|" % self.root.pk, "specialization": [self.spec.pk], "never_post_to_bluesky": ""})
        self.assertEqual(response.status_code, 302)
        self.kid.refresh_from_db()
        self.assertTrue(self.kid.never_post_to_bluesky)

        self.client.force_login(User.objects.create_superuser("boss", "boss@uni.edu", "x"))
        self.assertContains(self.client.get("/admin/academicPhylogeny/phd/%d/change/" % self.kid.pk),
                            "Never post to Bluesky")
        listing = "/admin/academicPhylogeny/phd/?never_post_to_bluesky__exact="
        self.assertContains(self.client.get(listing + "1"), "Bo Kid")
        self.assertNotContains(self.client.get(listing + "0"), "Bo Kid")

    def test_old_twitter_posts_do_not_count(self):
        socialMediaPosts.objects.create(PhD=self.kid, facebook=False, twitter=True)
        self.assertEqual(list(people_to_feature()), [self.kid])

    def test_post_text(self):
        self.assertEqual(write_post(self.kid), "Bo (Robert) O'Kid completed a PhD at Harvard in 1980, advised by Ada Root.")
        self.assertEqual(write_post(self.root), "Ada Root completed a PhD at Harvard in 1950. "
                                                "Root has advised 1 PhD in our database: Bo (Robert) O'Kid.")
        self.school.name = "H" * 100
        self.school.save()
        for i in range(4):
            self.kid.advisor.add(PhD.objects.create(
                firstName="A" * 90, lastName=str(i), school=self.school, validated=True,
                submitter_emailed_after_approval=True, submitter_email="a@b.edu", source_of_info="test"))
        text = write_post(PhD.objects.get(pk=self.kid.pk))
        self.assertLessEqual(len(text), MAX_POST_LENGTH)
        self.assertNotIn("advised by", text)

    @mock.patch("academicPhylogeny.bluesky.requests.post")
    def test_dry_run_sends_nothing(self, post):
        self.assertIn("https://www.bioanthtree.org/detail/Bo_Robert_OKid/"
                      "?utm_source=bluesky&utm_medium=social&utm_campaign=featured_profile", self.run_command("--dry-run"))
        post.assert_not_called()
        self.assertFalse(socialMediaPosts.objects.exists())

    @mock.patch("academicPhylogeny.bluesky.requests.post")
    def test_posts_once(self, post):
        post.return_value.json.return_value = {"accessJwt": "token", "did": "did:plc:x"}
        self.assertIn("Posted about", self.run_command())
        record = post.call_args.kwargs["json"]["record"]
        self.assertEqual(record["embed"]["external"]["uri"], "https://www.bioanthtree.org/detail/Bo_Robert_OKid/"
                      "?utm_source=bluesky&utm_medium=social&utm_campaign=featured_profile")
        self.assertTrue(socialMediaPosts.objects.get(PhD=self.kid).bluesky)
        calls = post.call_count
        self.assertIn("has been featured", self.run_command())
        self.assertEqual(post.call_count, calls)

    @mock.patch("academicPhylogeny.bluesky.requests.post", side_effect=requests.ConnectionError("down"))
    def test_failure_is_not_recorded(self, post):
        with self.assertRaises(CommandError):
            self.run_command()
        self.assertFalse(socialMediaPosts.objects.exists())

    @override_settings(BLUESKY_APP_PASSWORD="")
    def test_needs_settings(self):
        with self.assertRaisesMessage(CommandError, "BLUESKY_APP_PASSWORD"):
            self.run_command()


@override_settings(MAILCHIMP_URL="https://mailchimp.test/lists/1/members", MAILCHIMP_API_KEY="k")
class ChangeEmailTests(BaseTestCase):
    def setUp(self):
        self.user = User.objects.create_user("alice", "Alice@uni.edu", "s3cret-Pass!")
        self.client.force_login(self.user)
        patcher = mock.patch("academicPhylogeny.change_email.requests.patch")
        self.patch = patcher.start()
        self.patch.return_value.status_code = 200
        self.addCleanup(patcher.stop)

    def ask(self, email="alice@gmail.com", password="s3cret-Pass!"):
        return self.client.post("/change_email/", {"new_email": email, "password": password})

    def link(self):
        body = mail.outbox[-1].body
        return next(line for line in body.splitlines() if "/change_email/" in line).replace("http://testserver", "")

    def assertEmail(self, email):
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, email)

    def test_full_flow(self):
        self.assertContains(self.client.get("/"), "/change_email/")
        self.assertContains(self.client.post("/change_email/", {
            "new_email": "alice@gmail.com", "password": "s3cret-Pass!"}, follow=True), "Almost done!", count=1)
        self.assertEqual([m.to for m in mail.outbox], [["alice@gmail.com"]])
        link = self.link()
        response = self.client.get(link, follow=True)
        self.assertEqual(response.redirect_chain[-1][0], "/change_email/confirm/")
        self.assertContains(response, "alice@gmail.com")
        self.assertEmail("Alice@uni.edu")  # opening the link isn't enough
        self.patch.assert_not_called()

        self.assertContains(self.client.post("/change_email/confirm/", follow=True), "has been changed")
        self.assertEmail("alice@gmail.com")
        self.assertEqual(mail.outbox[-1].to, ["Alice@uni.edu"])
        self.assertNotIn("alice@gmail.com", mail.outbox[-1].body)
        self.assertEqual(self.patch.call_args.args[0], "https://mailchimp.test/lists/1/members/"
                         + hashlib.md5(b"alice@uni.edu").hexdigest())
        self.assertEqual(self.patch.call_args.kwargs["json"], {"email_address": "alice@gmail.com"})

        self.assertContains(self.client.get(link, follow=True), "already used")

    def test_requires_login(self):
        self.client.logout()
        for url in ["/change_email/", "/change_email/confirm/"]:
            self.assertRedirects(self.client.get(url), "/login/?next=" + url)

    def test_link_survives_logging_in(self):
        self.ask()
        self.client.logout()
        self.assertRedirects(self.client.get(self.link(), follow=True), "/login/?next=/change_email/confirm/")
        response = self.client.post("/login/", {"username": "alice", "password": "s3cret-Pass!",
                                                "next": "/change_email/confirm/"}, follow=True)
        self.assertContains(response, "alice@gmail.com")

    def test_bad_requests_send_nothing(self):
        User.objects.create_user("bob", "bob@uni.edu", "x")
        self.assertContains(self.ask(password="wrong"), "password isn&#x27;t right")
        self.assertContains(self.ask(email="BOB@uni.edu"), "already associated")
        self.assertContains(self.ask(email="Alice@uni.edu"), "already your email")
        self.assertContains(self.ask(email="nonsense"), "valid email")
        self.assertEqual(mail.outbox, [])

    def confirm_fails(self, link, text):
        self.assertContains(self.client.get(link, follow=True), text)
        self.client.post("/change_email/confirm/")
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "Alice@uni.edu")

    def test_unusable_links(self):
        self.ask()
        link = self.link()
        self.confirm_fails("/change_email/made-up/", "has expired")
        with mock.patch("academicPhylogeny.change_email.LINK_LIFETIME", -1):
            self.confirm_fails(link, "has expired")
        bob = User.objects.create_user("bob", "bob@uni.edu", "x")
        self.client.force_login(bob)
        self.confirm_fails(link, "another account")
        bob.refresh_from_db()
        self.assertEqual(bob.email, "bob@uni.edu")
        bob.email = "alice@gmail.com"  # taken since the link was sent
        bob.save()
        self.client.force_login(self.user)
        self.confirm_fails(link, "already associated")

    def test_changing_the_password_cancels_the_link(self):
        self.ask()
        self.user.set_password("another-Pass!")
        self.user.save()
        self.client.force_login(self.user)
        self.confirm_fails(self.link(), "has expired")

    def test_outside_failures_are_logged_and_do_not_block(self):
        self.ask()
        self.client.get(self.link())
        self.patch.side_effect = requests.ConnectionError("mailchimp down")
        with mock.patch("academicPhylogeny.change_email.EmailMessage.send", side_effect=OSError("mail down")):
            with self.assertLogs("academicPhylogeny.change_email", "ERROR") as logs:
                self.client.post("/change_email/confirm/")
        self.assertEqual(len(logs.records), 2)
        self.assertEmail("alice@gmail.com")

    def test_mailchimp_refusals_are_logged(self):
        for status, body, expected in [(404, "", "WARNING.*isn't on the mailing list"),
                                       (400, "Member Exists", "ERROR.*400 Member Exists")]:
            with self.subTest(status=status):
                User.objects.filter(pk=self.user.pk).update(email="Alice@uni.edu")
                response = requests.Response()
                response.status_code, response._content = status, body.encode()
                self.patch.return_value = response
                self.ask()
                self.client.get(self.link())
                with self.assertLogs("academicPhylogeny.change_email", "WARNING") as logs:
                    self.client.post("/change_email/confirm/")
                self.assertEqual(len(logs.output), 1)
                self.assertRegex(logs.output[0], expected)
                self.assertEmail("alice@gmail.com")

    def test_unsent_link_is_reported(self):
        with mock.patch("academicPhylogeny.change_email.EmailMessage.send", side_effect=OSError("mail down")):
            with self.assertLogs("academicPhylogeny", "ERROR"):
                self.assertContains(self.ask(), "couldn&#x27;t send")


class QuizDataMixin:
    """Enough made-up people for every type of quiz question.

    A founder (1930), 12 advisors (1960 on) and their students. Advisor number
    n has n + 2 students, spread unevenly over five schools, five
    specializations and seven years. The last student has 3 students too.
    """

    @classmethod
    def setUpTestData(cls):
        cls.schools = [school.objects.create(name=name) for name in [
            "Alpha College", "Birch Institute", "Cedar Polytechnic", "Dogwood Academy", "Elm State"]]
        cls.unknown = school.objects.create(name="Unknown")
        cls.specials = [specialization.objects.create(name="Special %s" % letter) for letter in "ABCDE"]
        cls.founder = cls.person("Fay", "Founder", 1930)
        cls.advisors = [cls.person("Advisor", "Number%d" % n, 1960 + n, [cls.founder], n) for n in range(1, 13)]
        count = 0
        for n, advisor in enumerate(cls.advisors, start=1):
            for _ in range(n + 2):
                # triangular spacing, so schools, years and specializations have different totals
                step = int((2 * count + 0.25) ** 0.5)
                student = cls.person("Student", "Number%d" % count, 1990 + step % 7, [advisor], step % 5,
                                     special=0 if count % 2 else step % 5)
                count += 1
        for n in range(3):
            cls.person("Grandstudent", "Number%d" % n, 2010, [student])

    @classmethod
    def person(cls, first, last, year=2000, advisors=(), group=0, special=None, **kwargs):
        fields = {"validated": True, "school": cls.schools[group % 5], "submitter_emailed_after_approval": True,
                  "submitter_email": "a@b.edu", "source_of_info": "test", **kwargs}
        person = PhD.objects.create(firstName=first, lastName=last, year=year, **fields)
        person.advisor.set(advisors)
        person.specialization.add(cls.specials[group % 5 if special is None else special])
        return person

    def setUp(self):
        cache.clear()  # the limit on starting rounds
        for name, value in [("MIN_SPECIALISTS", 5), ("MIN_SCHOOL_PHDS", 5),
                            ("BIG_NAME_STUDENTS", 3), ("HOOTON", "Fay Founder")]:
            patcher = mock.patch.object(quiz, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)


class QuizQuestionTests(QuizDataMixin, TestCase):
    every_type = [quiz.generations_from_hooton, *quiz.RECORD_QUESTIONS, *quiz.VARIED_QUESTIONS]

    def ask(self, question_type, seeds=50):
        """Every question of this type from a range of random seeds."""
        data = quiz.QuizData()
        questions = [question_type(data, random.Random(seed)) for seed in range(seeds)]
        return [q for q in questions if q]

    def right(self, question):
        return question["options"][question["answer"]]

    def test_every_type_gives_valid_questions(self):
        for question_type in self.every_type:
            with self.subTest(question_type=question_type.__name__):
                questions = self.ask(question_type)
                self.assertTrue(questions)
                for question in questions:
                    self.assertEqual(len(set(question["options"])), 4)
                    self.assertIn(question["answer"], range(4))
                    self.assertIn(self.right(question), question["explanation"])

    def test_most_students(self):
        for question in self.ask(quiz.most_students):
            self.assertEqual(self.right(question), "Advisor Number12")
            self.assertIn("14 students", question["explanation"])

    def test_comparison_answers_list_the_other_numbers(self):
        for question in self.ask(quiz.most_students):
            for option in question["options"]:
                if option != self.right(question):
                    first, last = option.split()
                    advisor = PhD.objects.get(firstName=first, lastName=last)
                    self.assertIn("%s (%d)" % (option, advisor.phd_set.count()), question["explanation"])
        for question in self.ask(quiz.earliest_phd):
            years = [int(year) for year in re.findall(r"\((\d+)\)", question["explanation"])]
            self.assertEqual(len(years), 3)
            self.assertEqual(years, sorted(years))
        for question_type in [*quiz.RECORD_QUESTIONS, quiz.more_students, quiz.busiest_year, quiz.average_students,
                              quiz.school_for_specialization, quiz.earliest_phd]:
            for question in self.ask(question_type):
                wrong = [option for option in question["options"] if option != self.right(question)]
                others = question["explanation"].split("The others: ")[1]
                self.assertTrue(all("%s (" % option in others for option in wrong))

    def test_most_students_follows_new_records(self):
        for n in range(20):
            self.person("New", "Student%d" % n, 2001, [self.advisors[0]])
        self.assertEqual(self.right(self.ask(quiz.most_students, 1)[0]), "Advisor Number1")

    def test_unapproved_people_are_ignored(self):
        for n in range(20):
            self.person("New", "Student%d" % n, 2001, [self.advisors[0]], validated=False)
        self.assertEqual(self.right(self.ask(quiz.most_students, 1)[0]), "Advisor Number12")

    def test_tie_for_first_place_is_skipped(self):
        self.person("Extra", "Student", 2001, [self.advisors[10]])  # now 14 each
        self.assertEqual(self.ask(quiz.most_students), [])

    def test_most_descendants(self):
        question = self.ask(quiz.most_descendants, 1)[0]
        self.assertEqual(self.right(question), "Fay Founder")
        self.assertIn("%d descendants" % (PhD.objects.count() - 1), question["explanation"])

    def test_descendants_survive_a_loop_in_the_data(self):
        self.founder.advisor.add(self.advisors[0])
        found = quiz.QuizData().descendants(self.founder.pk)
        self.assertEqual(len(found), PhD.objects.count() - 1)

    def test_unknown_school_is_never_used(self):
        for n in range(60):
            self.person("Lost", "Person%d" % n, 1995, school=self.unknown)
        for question_type in [quiz.biggest_school, quiz.which_school, quiz.school_for_specialization]:
            for question in self.ask(question_type):
                self.assertNotIn("Unknown", question["options"])

    def test_duplicate_school_records_are_not_offered_together(self):
        self.assertTrue(quiz.same_school("The Pennsylvania State University", "Pennsylvania State University"))
        self.assertTrue(quiz.same_school("University of Illinois at Urbana-Champaign",
                                         "University of Illinois, Urbana-Champaign"))
        self.assertTrue(quiz.same_school("University of Texas at Austin", "University of Texas at Austinb"))
        self.assertFalse(quiz.same_school("University of Texas at Austin", "University of Texas at San Antonio"))
        self.assertFalse(quiz.same_school("University of Washington", "Washington University in St. Louis"))

    def test_comparisons_have_a_clear_winner(self):
        counts = {str(p): p.phd_set.count() for p in PhD.objects.all()}
        for question in self.ask(quiz.more_students):
            values = [counts[option] for option in question["options"]]
            best = values.pop(question["answer"])
            self.assertTrue(all(value * 1.1 < best for value in values))

        for question in self.ask(quiz.busiest_year):
            values = [PhD.objects.filter(year=int(option)).count() for option in question["options"]]
            best = values.pop(question["answer"])
            self.assertTrue(all(value * 1.1 < best for value in values))

    def test_average_students_counts_people_without_any(self):
        for question in self.ask(quiz.average_students):
            averages = []
            for name in question["options"]:
                people = PhD.objects.filter(specialization__name=name)
                averages.append(sum(p.phd_set.count() for p in people) / people.count())
            self.assertEqual(averages.index(max(averages)), question["answer"])
            self.assertIn("%.2f students" % max(averages), question["explanation"])

    def test_relationship_questions_have_one_right_answer(self):
        def by_name(name):
            first, last = name.split(" ", 1)
            return PhD.objects.get(firstName=first, lastName=last)

        for question in self.ask(quiz.whose_student):
            advisor = question["text"].split("student of ")[1].rstrip("?")
            is_student = [by_name(option).advisor.filter(pk=by_name(advisor).pk).exists()
                          for option in question["options"]]
            self.assertEqual([i for i, yes in enumerate(is_student) if yes], [question["answer"]])
        for question in self.ask(quiz.who_advised):
            student = by_name(question["text"].split("Who was ")[1].split("'s PhD")[0])
            is_advisor = [student.advisor.filter(pk=by_name(option).pk).exists() for option in question["options"]]
            self.assertEqual([i for i, yes in enumerate(is_advisor) if yes], [question["answer"]])

    def test_people_with_two_advisors_are_not_asked_about(self):
        for advisor in self.advisors:
            advisor.advisor.add(self.person("Co", "Advisor%d" % advisor.pk, 1935, validated=False))
        for question in self.ask(quiz.who_advised):
            self.assertNotIn("Who was Advisor", question["text"])

    def test_people_who_opted_out_are_never_named(self):
        PhD.objects.filter(pk__in=[self.advisors[11].pk, self.advisors[5].pk]).update(never_post_to_bluesky=True)
        for question_type in self.every_type:
            for question in self.ask(question_type):
                text = json.dumps(question)
                self.assertNotIn("Advisor Number12", text)
                self.assertNotIn("Advisor Number6", text)

    def test_generations_from_hooton(self):
        last_student = PhD.objects.get(lastName="Number0", firstName="Grandstudent").advisor.get()
        questions = self.ask(quiz.generations_from_hooton, 100)
        # everyone else with enough students is one generation down, so only this person can be the answer
        for question in questions:
            self.assertEqual(self.right(question), str(last_student))
            self.assertEqual(question["text"], "Which of these people is 2 academic generations removed from Fay Founder?")
            self.assertEqual(question["explanation"],
                             "The line runs Fay Founder → Advisor Number12 → %s." % last_student)

    def test_generations_leave_out_people_with_unequal_routes(self):
        generations = quiz.QuizData().generations_from(self.founder.pk)
        self.assertEqual(generations[self.advisors[0].pk], 1)
        self.advisors[0].advisor.add(self.advisors[1])  # now both one and two generations down
        generations = quiz.QuizData().generations_from(self.founder.pk)
        self.assertNotIn(self.advisors[0].pk, generations)
        self.assertEqual(generations[self.advisors[1].pk], 1)

    def test_generations_survive_a_loop_in_the_data(self):
        self.founder.advisor.add(self.advisors[0])
        quiz.QuizData().generations_from(self.founder.pk)
        self.ask(quiz.generations_from_hooton)

    def test_round_works_without_hooton(self):
        with mock.patch.object(quiz, "HOOTON", "Nobody Here"):
            self.assertEqual(len(quiz.build_round()), quiz.ROUND_LENGTH)

    def test_round(self):
        rounds = [quiz.build_round(random.Random(seed)) for seed in range(20)]
        for questions in rounds:
            self.assertEqual(len(questions), quiz.ROUND_LENGTH)
            self.assertEqual(len({q["text"] for q in questions}), quiz.ROUND_LENGTH)
            self.assertEqual([q["kind"] for q in questions].count("generations_from_hooton"), 1)
            kinds = [q["kind"] for q in questions]
            self.assertEqual(sum(kinds.count(f.__name__) for f in quiz.RECORD_QUESTIONS), 1)
            self.assertFalse({"most_students", "more_students"} <= set(kinds))
        self.assertGreater(len({json.dumps(questions) for questions in rounds}), 15)

    def test_round_avoids_given_record_questions(self):
        for seed in range(20):
            questions = quiz.build_round(random.Random(seed), avoid={"most_students"})
            self.assertEqual(len(questions), quiz.ROUND_LENGTH)
            self.assertEqual(len(quiz.record_kinds(questions) - {"most_students"}), 1)
            self.assertNotIn("most_students", quiz.record_kinds(questions))

    def test_round_uses_few_queries(self):
        with self.assertNumQueries(5):
            quiz.build_round()

    def test_thin_data_gives_no_round(self):
        PhD.objects.exclude(pk=self.founder.pk).delete()
        self.assertIsNone(quiz.build_round())
        PhD.objects.all().delete()
        self.assertIsNone(quiz.build_round())


class QuizNameTests(SimpleTestCase):
    def test_accepts_ordinary_names(self):
        for name in ["Al", "Ann 455", "José", "Yuki Kinoshita", "Nazir", "Hancock", "Cassidy", "Dick Smith",
                     "Matsushita", "Scunthorpe", "J.R. Napier", "O'Higgins", "李明", "Therapist", "Lucy3.2mya"]:
            with self.subTest(name=name):
                validate_name(clean_name(name))

    def test_refuses_offensive_names_and_links(self):
        for name in ["Fuck", "xXfuckXx", "FUUUUCK", "f u c k", "f.u.c.k", "sh1t", "$hit", "a55", "Big Cock", "fück",
                     "buy.example.com", "http://x", "me@mail.org", "www.spam", "!!!", "x", "", "a" * 21]:
            with self.subTest(name=name), self.assertRaises(ValidationError):
                validate_name(clean_name(name))

    def test_removes_invisible_characters(self):
        self.assertEqual(clean_name("  Lu\u200bcy \u202e\n  A. "), "Lucy A.")


class QuizPlayTests(QuizDataMixin, TestCase):
    def start(self, client=None):
        client = client or self.client
        self.assertRedirects(client.post("/quiz/start/"), "/quiz/play/")
        return QuizRound.objects.get(pk=client.session["quiz_round"])

    def answer(self, quiz_round, correct=True, client=None):
        quiz_round.refresh_from_db()
        right = quiz_round.questions[quiz_round.current]["answer"]
        response = (client or self.client).post(
            "/quiz/play/", {"question": quiz_round.current, "choice": right if correct else (right + 1) % 4})
        quiz_round.refresh_from_db()
        return response

    def next(self, client=None):
        return (client or self.client).post("/quiz/play/", {"next": "1"})

    def play(self, correct=10, seconds=60, client=None):
        quiz_round = self.start(client)
        for i in range(10):
            self.answer(quiz_round, i < correct, client)
            self.next(client)
        # the clock can't be faked from the browser, so set it here
        QuizRound.objects.filter(pk=quiz_round.pk).update(milliseconds=seconds * 1000)
        quiz_round.refresh_from_db()
        return quiz_round

    def entry(self, name, score=5, seconds=60, **kwargs):
        return QuizRound.objects.create(questions=[], name=name, score=score, milliseconds=seconds * 1000,
                                        finished_at=timezone.now(), **kwargs)

    def test_whole_round(self):
        response = self.client.get("/quiz/")
        self.assertContains(response, "Start the quiz")
        self.assertContains(response, "Nobody is on the leaderboard yet")
        quiz_round = self.play(correct=7)
        self.assertEqual((quiz_round.score, quiz_round.current), (7, 10))
        self.assertContains(self.client.get("/quiz/play/"), "See your results")

        response = self.client.get("/quiz/results/")
        self.assertContains(response, "You scored 7 out of 10")
        self.assertContains(response, "Correct!", count=7)
        self.assertContains(response, "The right answer is", count=3)
        self.assertRedirects(self.client.post("/quiz/results/", {"name": " Lucy  A "}), "/quiz/results/")
        self.assertContains(self.client.get("/quiz/results/"), "You're on the leaderboard, Lucy A!")
        self.assertEqual([e.name for e in QuizRound.leaderboard()], ["Lucy A"])
        self.assertContains(self.client.get("/quiz/"), "Lucy A")

    def test_record_question_differs_from_the_previous_round(self):
        previous = set()
        for _ in range(12):
            record = quiz.record_kinds(self.start().questions)
            self.assertEqual(len(record), 1)
            self.assertNotEqual(record, previous)
            previous = record

    def test_wrong_answers_get_different_messages(self):
        quiz_round = self.play(correct=0)
        messages = [question["wrong_message"] for question in quiz_round.questions]
        self.assertEqual(sorted(messages), sorted(quiz.WRONG_MESSAGES))
        self.assertEqual(len(set(messages)), quiz.ROUND_LENGTH)
        for _ in range(2):  # the same each time the page is loaded
            reviews = self.client.get("/quiz/results/").context["reviews"]
            self.assertEqual([answer["wrong_message"] for answer in reviews], messages)
        self.assertContains(self.client.get("/quiz/play/"), escape(messages[-1]))

    def test_answer_is_not_sent_before_it_is_given(self):
        quiz_round = self.start()
        question = quiz_round.questions[0]
        response = self.client.get("/quiz/play/")
        self.assertEqual(set(response.context["question"]), {"text", "note", "options"})
        self.assertNotContains(response, question["explanation"], html=False)
        self.assertNotContains(response, "right answer")
        self.assertIn("no-store", response["Cache-Control"])
        self.assertNotIn("answer", json.dumps(dict(self.client.session)))
        self.answer(quiz_round, correct=False)
        self.assertContains(self.client.get("/quiz/play/"), "The right answer is")

    def test_answer_cannot_be_changed(self):
        quiz_round = self.start()
        self.answer(quiz_round, correct=False)
        right = quiz_round.questions[0]["answer"]
        self.client.post("/quiz/play/", {"question": 0, "choice": right})
        self.next()
        self.client.post("/quiz/play/", {"question": 0, "choice": right})  # an old tab
        quiz_round.refresh_from_db()
        self.assertEqual((quiz_round.score, quiz_round.current, len(quiz_round.answers)), (0, 1, 1))

    def test_simultaneous_answers_count_once(self):
        quiz_round = self.start()
        right = str(quiz_round.questions[0]["answer"])
        copies = [QuizRound.objects.get(pk=quiz_round.pk) for _ in range(2)]
        for copy in copies:
            quiz_views.record_answer(copy, "0", right)
        quiz_round.refresh_from_db()
        self.assertEqual((quiz_round.score, quiz_round.current), (1, 1))

    def test_bad_answers_are_ignored(self):
        quiz_round = self.start()
        for data in [{}, {"question": 0}, {"question": 0, "choice": 4}, {"question": 0, "choice": -1},
                     {"question": 0, "choice": "x"}, {"question": 5, "choice": 0}, {"choice": 0},
                     {"question": 0, "choice": "\u0661"}]:
            with self.subTest(data=data):
                self.assertRedirects(self.client.post("/quiz/play/", {**data, "score": 10}), "/quiz/play/")
                quiz_round.refresh_from_db()
                self.assertEqual((quiz_round.current, quiz_round.score), (0, 0))

    def test_questions_cannot_be_skipped(self):
        quiz_round = self.start()
        self.next()
        quiz_round.refresh_from_db()
        self.assertEqual(quiz_round.current, 0)
        self.assertRedirects(self.client.get("/quiz/results/"), "/quiz/play/")
        self.client.post("/quiz/results/", {"name": "Lucy"})
        quiz_round.refresh_from_db()
        self.assertEqual(quiz_round.name, "")

    def test_clock_runs_only_while_a_question_is_shown(self):
        quiz_round = self.start()
        now = timezone.now()
        QuizRound.objects.filter(pk=quiz_round.pk).update(question_shown_at=now - timedelta(seconds=30))
        self.client.get("/quiz/play/")  # reloading doesn't restart it
        self.answer(quiz_round)
        self.assertGreaterEqual(quiz_round.milliseconds, 30000)
        self.assertLess(quiz_round.milliseconds, 40000)
        self.assertIsNone(quiz_round.question_shown_at)

    def test_finished_round_cannot_be_replayed_or_renamed(self):
        quiz_round = self.play(correct=3)
        self.client.post("/quiz/play/", {"question": 9, "choice": quiz_round.questions[9]["answer"]})
        self.next()
        self.client.post("/quiz/results/", {"name": "Lucy", "score": 10})
        self.client.post("/quiz/results/", {"name": "Other"})
        quiz_round.refresh_from_db()
        self.assertEqual((quiz_round.score, quiz_round.name), (3, "Lucy"))
        self.assertEqual(QuizRound.objects.count(), 1)

    def test_other_visitors_cannot_reach_a_round(self):
        self.play()
        stranger = Client()
        self.assertRedirects(stranger.get("/quiz/play/"), "/quiz/")
        self.assertRedirects(stranger.post("/quiz/results/", {"name": "Thief"}), "/quiz/")
        self.assertFalse(QuizRound.objects.filter(name="Thief").exists())

    def test_get_does_not_start_a_round(self):
        self.assertEqual(self.client.get("/quiz/start/").status_code, 405)
        self.client.get("/quiz/")
        self.assertEqual(QuizRound.objects.count(), 0)
        self.assertNotIn("sessionid", self.client.cookies)

    def test_posts_need_a_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        for url in ["/quiz/start/", "/quiz/play/", "/quiz/results/"]:
            self.assertEqual(client.post(url).status_code, 403)

    def test_name_is_checked(self):
        quiz_round = self.play()
        for data in [{"name": "fuck"}, {"name": "x.com"}, {"name": ""}, {"name": "Bot", "website": "http://x"}]:
            with self.subTest(data=data):
                self.assertEqual(self.client.post("/quiz/results/", data).status_code, 200)
                quiz_round.refresh_from_db()
                self.assertEqual(quiz_round.name, "")

    def test_implausibly_fast_round_cannot_be_entered(self):
        quiz_round = self.play(seconds=2)
        self.assertContains(self.client.get("/quiz/results/"), "too quick")
        self.client.post("/quiz/results/", {"name": "Bot"})
        quiz_round.refresh_from_db()
        self.assertEqual(quiz_round.name, "")

    def test_names_are_escaped(self):
        self.play()
        self.client.post("/quiz/results/", {"name": "<b>Lucy</b>"})
        for url in ["/quiz/", "/quiz/results/"]:
            response = self.client.get(url)
            self.assertNotContains(response, "<b>Lucy")
            self.assertContains(response, "&lt;b&gt;Lucy")

    def test_leaderboard_order(self):
        self.entry("Slow", 9, 90)
        self.entry("Low", 5, 20)
        self.entry("Fast", 9, 30)
        self.entry("fast", 10, 80)  # the same name's best round counts
        self.entry("Rude", 10, 25, hidden=True)
        self.entry("", 10, 25)
        self.assertEqual([e.name for e in QuizRound.leaderboard()], ["fast", "Slow", "Low"])
        for n in range(30):
            self.entry("Player %d" % n)
        self.assertEqual(len(QuizRound.leaderboard()), 20)

    def test_time_taken(self):
        self.assertEqual(QuizRound(milliseconds=61999).time_taken, "1:01.9")
        self.assertEqual(QuizRound(milliseconds=5000).time_taken, "0:05.0")

    def test_old_unnamed_rounds_are_deleted(self):
        old = self.start()
        kept = self.entry("Lucy")
        QuizRound.objects.update(started_at=timezone.now() - timedelta(days=2))
        self.start(Client())
        self.assertFalse(QuizRound.objects.filter(pk=old.pk).exists())
        self.assertTrue(QuizRound.objects.filter(pk=kept.pk).exists())
        self.assertRedirects(self.client.get("/quiz/play/"), "/quiz/")

    def test_starts_are_limited_per_address(self):
        with mock.patch.object(quiz_views, "STARTS_ALLOWED", 2):
            for _ in range(2):
                self.client.post("/quiz/start/", headers={"x-forwarded-for": "1.1.1.1"})
            # a made-up address in front doesn't get around it
            response = self.client.post("/quiz/start/", headers={"x-forwarded-for": "9.9.9.9, 1.1.1.1"}, follow=True)
            self.assertContains(response, "Too many quizzes")
            self.assertEqual(QuizRound.objects.count(), 2)
            self.client.post("/quiz/start/", headers={"x-forwarded-for": "2.2.2.2"})
            self.assertEqual(QuizRound.objects.count(), 3)

    def test_quiz_unavailable_when_data_is_thin(self):
        PhD.objects.all().delete()
        response = self.client.post("/quiz/start/", follow=True)
        self.assertContains(response, "available right now")

    def test_admin_can_hide_and_delete_entries(self):
        admin = User.objects.create_superuser("boss", "boss@b.edu", "pw")
        self.client.force_login(admin)
        entry, other = self.entry("Rude"), self.entry("Spam")
        self.entry("")
        url = "/admin/academicPhylogeny/quizround/"
        self.assertEqual({e.name for e in self.client.get(url).context["cl"].result_list}, {"Rude", "Spam"})
        self.assertEqual(self.client.get("%s%d/change/" % (url, entry.pk)).status_code, 200)
        self.assertEqual(self.client.get(url + "add/").status_code, 403)
        self.client.post(url, {"action": "hide_entries", "_selected_action": [entry.pk]})
        self.assertEqual([e.name for e in QuizRound.leaderboard()], ["Spam"])
        self.client.post("%s%d/delete/" % (url, other.pk), {"post": "yes"})
        self.assertEqual(QuizRound.leaderboard(), [])
        self.client.post(url, {"action": "show_entries", "_selected_action": [entry.pk]})
        self.assertEqual([e.name for e in QuizRound.leaderboard()], ["Rude"])

    def test_share_links(self):
        self.play(correct=8)
        self.client.post("/quiz/results/", {"name": "Lucy"})
        for url, message in [("/quiz/", "How well do you know"), ("/quiz/results/", "I scored 8 out of 10")]:
            response = self.client.get(url)
            share = response.context["share"]
            self.assertIn(message, share["message"])
            for link in ["bluesky", "facebook"]:
                self.assertContains(response, 'href="%s"' % escape(share[link]))
            links = [value for key, value in share.items() if key != "message"]
            self.assertNotIn("Lucy", json.dumps(share))
            self.assertTrue(all("bioanthtree.org" in link for link in links))
        self.assertNotIn("8", share["facebook"] + share["copy_address"])
        # the quiz has its own link preview
        self.assertContains(response, 'property="og:url" content="https://www.bioanthtree.org/quiz/"')
        self.assertContains(response, 'property="og:title" content="How well do you know')
        self.assertContains(response, 'content="https://www.bioanthtree.org/static/images/quiz-share.png"')
        self.assertIsNotNone(finders.find("images/quiz-share.png"))
        self.assertContains(self.client.get("/"), 'property="og:description" content="Tracing the academic')
        self.assertEqual(self.client.head("/quiz/").status_code, 200)

    def test_sharing_loads_nothing_from_social_networks(self):
        self.play()
        for url in ["/quiz/", "/quiz/results/"]:
            html = self.client.get(url).content.decode()
            loaded = re.findall(r"<(?:script|img|iframe|link)[^>]*(?:src|href)=\"([^\"]*)", html)
            self.assertTrue(loaded)
            self.assertFalse([u for u in loaded if re.search("facebook|fbcdn|instagram|bsky", u)])

    def test_analytics_ignores_the_question_page(self):
        self.start()
        response = self.client.get("/quiz/play/")
        self.assertEqual(response.wsgi_request.path, "/quiz/play/")
        self.assertContains(response, 'data-ignore-pages="/quiz/play/"')

    def test_links_to_people_have_utm_parameters(self):
        quiz_round = self.play()
        person = PhD.objects.get(pk=next(q["person"] for q in quiz_round.questions if q["person"]))
        link = "/detail/%s/?utm_source=quiz&utm_medium=answer&utm_content=results" % person.URL_for_detail
        self.assertContains(self.client.get("/quiz/results/"), 'href="%s"' % escape(link))
        self.assertEqual(self.client.get(link).context["thePhD"], person)  # with no redirect on the way

        quiz_round = self.start()
        while not quiz_round.questions[quiz_round.current]["person"]:
            self.answer(quiz_round)
            self.next()
            quiz_round.refresh_from_db()
        self.answer(quiz_round)
        self.assertContains(self.client.get("/quiz/play/"), "utm_content=question")

    def test_navigation_link(self):
        self.assertContains(self.client.get("/"), 'href="/quiz/"', count=2)
