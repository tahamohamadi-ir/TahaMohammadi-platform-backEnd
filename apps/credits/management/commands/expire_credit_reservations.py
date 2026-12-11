from django.core.management.base import BaseCommand

from apps.credits.services import expire_stale_reservations


class Command(BaseCommand):
    help = "Release expired HELD credit reservations back to member wallets."

    def handle(self, *args, **options):
        count = expire_stale_reservations()
        self.stdout.write(self.style.SUCCESS(f"Expired {count} stale reservation(s)."))
