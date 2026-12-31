"""Issue a scoped AdminApiToken for MCP / CLI CMS tooling."""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from apps.security.models import ADMIN_API_TOKEN_SCOPES
from apps.security.tokens import DEFAULT_TOKEN_SCOPES, issue_admin_token


class Command(BaseCommand):
    help = "Create a scoped AdminApiToken and print the raw token ONCE to stdout."

    def add_arguments(self, parser):
        parser.add_argument("--email", required=True, help="Active staff user email.")
        parser.add_argument(
            "--name", required=True, help="Label for this token (e.g. antigravity-local)."
        )
        parser.add_argument(
            "--scopes",
            default=",".join(DEFAULT_TOKEN_SCOPES),
            help=f"Comma-separated scopes: {','.join(ADMIN_API_TOKEN_SCOPES)}",
        )
        parser.add_argument(
            "--days",
            type=int,
            default=None,
            help="Optional expiry in days from now.",
        )

    def handle(self, *args, **options):
        user_model = get_user_model()
        email = options["email"].strip()
        user = user_model.objects.filter(email__iexact=email).first()
        if user is None:
            raise CommandError(f"No user found with email {email!r}.")
        try:
            record, raw_token = issue_admin_token(
                user=user,
                name=options["name"],
                scopes=options["scopes"],
                days=options["days"],
            )
        except ValueError as exc:
            raise CommandError(str(exc)) from None

        self.stdout.write(f"token={raw_token}")
        self.stdout.write(f"prefix={record.prefix}")
        self.stdout.write(f"name={record.name}")
        self.stdout.write(f"scopes={','.join(record.scopes)}")
        expiry = record.expires_at.isoformat() if record.expires_at else "never"
        self.stdout.write(f"expires_at={expiry}")
        self.stderr.write(
            "Store this token in your environment (TAHA_CMS_TOKEN). It will NOT be shown again."
        )
