import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from academicPhylogeny.bluesky import people_to_feature, profile_url, send_post, write_post


class Command(BaseCommand):
    help = "features the next person with a claimed profile on Bluesky"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", type=int, nargs="?", const=1, metavar="N",
                            help="show the next N posts (default 1) without sending anything")

    def handle(self, *args, **options):
        people = people_to_feature()

        if options["dry_run"] is not None:
            for person in people[:max(options["dry_run"], 0)]:
                self.stdout.write("%s\n%s\n" % (write_post(person), profile_url(person)))
            self.stdout.write("%d people left to feature. Nothing was posted." % people.count())
            return

        if not (settings.BLUESKY_HANDLE and settings.BLUESKY_APP_PASSWORD):
            raise CommandError("Set BLUESKY_HANDLE and BLUESKY_APP_PASSWORD in .env first.")

        person = people.first()
        if person is None:
            self.stdout.write("Everyone with a claimed profile has been featured.")
            return
        try:
            send_post(person, settings.BLUESKY_HANDLE, settings.BLUESKY_APP_PASSWORD)
        except requests.RequestException as error:
            detail = error.response.text if error.response is not None else ""
            raise CommandError("Could not post about %s: %s %s" % (person, error, detail))
        self.stdout.write(self.style.SUCCESS("Posted about %s" % person))
