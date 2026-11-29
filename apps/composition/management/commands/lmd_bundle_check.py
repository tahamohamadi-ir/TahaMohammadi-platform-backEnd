"""Check an LMD Bundle v2 file without a database (Learning v2 plan B1-08)."""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from apps.composition.lmd_bundle import check_bundle


class Command(BaseCommand):
    help = "Check an LMD Bundle v2 file; exit 1 when it has errors."

    def add_arguments(self, parser):
        parser.add_argument("path")
        parser.add_argument("--json", action="store_true", help="print the check result as JSON")
        parser.add_argument("--no-lint", action="store_true", help="skip teaching-quality warnings")

    def handle(self, *args, **options):
        path = Path(options["path"])
        if not path.is_file():
            raise CommandError(f"no such file: {path}")
        result = check_bundle(path.read_text(encoding="utf-8"), lint=not options["no_lint"])
        report = result.report()
        if options["json"]:
            self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            for issue in report["errors"]:
                self.stdout.write(f"ERROR {issue['code']} line {issue['line']}: {issue['message']}")
            for lesson in report["lessons"]:
                for issue in lesson["errors"]:
                    self.stdout.write(
                        f"ERROR {issue['code']} [{lesson['slug']} {issue['locale'] or ''}] "
                        f"line {issue['line']}: {issue['message']}"
                    )
                for issue in lesson["warnings"]:
                    self.stdout.write(
                        f"warn  {issue['code']} [{lesson['slug']}] "
                        f"line {issue['line']}: {issue['message']}"
                    )
            self.stdout.write(
                f"{'OK' if report['ok'] else 'FAILED'}: {len(report['chapters'])} chapters, "
                f"{len(report['lessons'])} lessons"
            )
        if not report["ok"]:
            raise SystemExit(1)
