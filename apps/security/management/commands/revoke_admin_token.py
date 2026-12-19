"""Revoke an AdminApiToken by prefix or name."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from apps.security.models import AdminApiToken


class Command(BaseCommand):
    help = "Revoke one or more active AdminApiTokens by --prefix or --name."

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--prefix", help="Token prefix (e.g. tm_adm_abc12).")
        group.add_argument("--name", help="Exact token label.")

    def handle(self, *args, **options):
        qs = AdminApiToken.objects.filter(revoked_at__isnull=True)
        if options.get("prefix"):
            qs = qs.filter(prefix=options["prefix"].strip())
        else:
            qs = qs.filter(name=options["name"].strip())
        count = qs.update(revoked_at=timezone.now())
        if count == 0:
            raise CommandError("No matching active AdminApiToken found.")
        self.stdout.write(f"revoked={count}")
