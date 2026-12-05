"""Import an LMD Bundle v2 into a course as drafts (Learning v2 B1-04, server side).

The same check and write as ``POST /admin/learning/courses/{id}/import/commit``,
for an operator shell on the server. By default it writes drafts and refuses to
touch published lessons, like the API. Two operator-only flags, for a release
the owner asked for:

- ``--update-published`` also writes new text into published lessons (their
  public page keeps its last snapshot until they are published again);
- ``--publish`` publishes every lesson of the bundle in both languages, with a
  fresh publication snapshot, exactly as the admin's "Publish both languages".

Usage:
  python manage.py lmd_bundle_import --course <slug> <path|-> [--accept-warnings]
      [--dry-run] [--update-published] [--publish]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.content.learning_import import commit_import, course_pair, plan_import, publish_lesson
from apps.content.models import Course, Lesson


class Command(BaseCommand):
    help = "Import an LMD bundle v2 into a course (drafts only)."

    def add_arguments(self, parser):
        parser.add_argument("path", help="bundle file, or - for standard input")
        parser.add_argument("--course", required=True, help="course slug")
        parser.add_argument("--locale", default="fa", help="locale of the course row to use")
        parser.add_argument("--accept-warnings", action="store_true")
        parser.add_argument("--dry-run", action="store_true", help="check only, write nothing")
        parser.add_argument(
            "--update-published", action="store_true", help="also update published lessons"
        )
        parser.add_argument(
            "--publish", action="store_true", help="publish every bundle lesson (both languages)"
        )

    def handle(self, *args, **options):
        if options["path"] == "-":
            text = sys.stdin.buffer.read().decode("utf-8")
        else:
            path = Path(options["path"])
            if not path.is_file():
                raise CommandError(f"no such file: {path}")
            text = path.read_text(encoding="utf-8")
        course = Course.objects.filter(slug=options["course"], locale=options["locale"]).first()
        if course is None:
            raise CommandError(f"no {options['locale']} course '{options['course']}'")
        plan = plan_import(course, text, update_published=options["update_published"])
        report = plan.report()
        summary = {
            "ok": report["ok"],
            "errors": report["errors"],
            "lessons": [
                {
                    "slug": lesson["slug"],
                    "action": lesson["action"],
                    "errors": lesson["errors"],
                    "warnings": [w["code"] for w in lesson["warnings"]],
                }
                for lesson in report["lessons"]
            ],
        }
        self.stdout.write(json.dumps(summary, ensure_ascii=False, indent=2))
        if not report["ok"] or plan.blocked:
            raise CommandError("bundle has errors or published lessons; nothing written")
        if plan.has_warnings and not options["accept_warnings"]:
            raise CommandError("bundle has warnings; pass --accept-warnings to write")
        if options["dry_run"]:
            self.stdout.write("dry run: nothing written")
            return
        with transaction.atomic():
            counts = commit_import(course, plan)
            published = 0
            if options["publish"]:
                slugs = [lesson.slug for lesson in plan.check.lessons]
                course.refresh_from_db()
                courses = [c for c in course_pair(course).values() if c is not None]
                for item in Lesson.objects.select_for_update().filter(
                    course__in=courses, slug__in=slugs
                ):
                    publish_lesson(item)
                    published += 1
        self.stdout.write(f"written: {counts}; published: {published}")
