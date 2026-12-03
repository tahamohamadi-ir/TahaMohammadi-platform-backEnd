"""Delete learning sync codes unused for 180 days (Learning v2 P6-06)."""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.api.public_learning_sync import SYNC_RETENTION_DAYS, prune


class Command(BaseCommand):
    help = f"Delete learning sync codes unused for {SYNC_RETENTION_DAYS} days."

    def handle(self, *args, **options):
        self.stdout.write(f"deleted: {prune()}")
