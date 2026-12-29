import csv
import hashlib
import io
import json
from unittest import mock

from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings

import requests

from .bluesky import MAX_POST_LENGTH, people_to_feature, write_post
from .models import PhD, PhDupdate, UserProfile, school, socialMediaPosts, specialization, userContact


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
