"""Rebuild Enrollment and LessonCompletion from the progress documents.

ADR-0012 decision 4 makes the projection replayable: this command proves it and
is the repair path after a content change (a lesson published or unpublished)
alters what a document projects to.
"""

from django.core.management.base import BaseCommand

from apps.membership.models import Account, AccountState
from apps.membership.projection import project_account


class Command(BaseCommand):
    help = "Rebuild member learning projections from the stored progress documents."

    def add_arguments(self, parser):
        parser.add_argument("--member", type=int, help="One account id instead of all.")

    def handle(self, *args, **options):
        rows = Account.objects.exclude(state=AccountState.CLOSED).select_related("progress")
        if options.get("member"):
            rows = rows.filter(pk=options["member"])
        total = {"accounts": 0, "completions": 0, "enrollments": 0}
        for account in rows.iterator():
            result = project_account(account)
            total["accounts"] += 1
            total["completions"] += result["completions"]
            total["enrollments"] += result["enrollments"]
        self.stdout.write(
            self.style.SUCCESS(
                "rebuilt {accounts} account(s): {completions} completion(s), "
                "{enrollments} enrollment(s)".format(**total)
            )
        )
