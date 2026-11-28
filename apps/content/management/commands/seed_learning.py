"""Seed the pilot Learning course as drafts (Learning plan C-L02).

Creates the "Elementary linear algebra" course (Persian), chapter 4 and the
"Linear combinations" lesson with a one-block story. Everything is created as
``draft``: the owner reviews and publishes from the admin. Existing records are
left untouched unless ``--force`` is given, which replaces only the lesson's
story blocks.

Usage: python manage.py seed_learning [--force]
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.composition.blocks import KIND_STORY, validate_block_settings
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import Chapter, Course, Lesson

SEEDS = Path(__file__).resolve().parents[2] / "seeds" / "learning"

COURSE = {
    "slug": "elementary-linear-algebra",
    "locale": "fa",
    "title": "جبر خطی مقدماتی",
    "description": "یادداشت‌های درسی جبر خطی، فصل به فصل، با مثال حل‌شده، تمرین و صفحه‌های تعاملی.",
    "course_kind": "study",
    "source_title": "Elementary Linear Algebra",
    "source_authors": "Ron Larson",
    "source_edition": "8",
    "course_language": "fa",
    "course_format": "self_paced",
    "license": "all-rights-reserved",
}
CHAPTER = {"slug": "ch4", "title": "فضاهای برداری", "position": 4, "source_ref": "Larson 8e, Ch. 4"}
LESSON = {
    "slug": "linear-combinations",
    "title": "ترکیب خطی",
    "position": 2,
    "minutes": 20,
    "source_ref": "§4.1",
    "summary": "ترکیب خطی چیست، چطور ضریب‌ها را پیدا کنیم و چه وقت هیچ ضریبی وجود ندارد.",
    "objectives": "تشخیص اینکه یک بردار ترکیب خطی بردارهای دیگر هست یا نه\nپیدا کردن ضریب‌ها با حل یک دستگاه خطی",  # noqa: E501
    "file": "linear-combinations.fa.lmd",
}


class Command(BaseCommand):
    help = "Create the pilot Learning course, chapter and lesson as drafts."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--force", action="store_true", help="Replace the lesson story blocks.")

    @transaction.atomic
    def handle(self, *args, **options) -> None:
        force = options["force"]
        course, created = Course.objects.get_or_create(
            locale=COURSE["locale"],
            slug=COURSE["slug"],
            defaults={k: v for k, v in COURSE.items() if k not in ("locale", "slug")}
            | {"status": "draft"},
        )
        self.stdout.write(f"course {course.slug}: {'created' if created else 'kept'}")
        chapter, created = Chapter.objects.get_or_create(
            course=course,
            slug=CHAPTER["slug"],
            defaults={k: v for k, v in CHAPTER.items() if k != "slug"},
        )
        self.stdout.write(f"chapter {chapter.slug}: {'created' if created else 'kept'}")

        lmd = (SEEDS / LESSON["file"]).read_text(encoding="utf-8")
        settings = {"lmd": lmd}
        validate_block_settings("lesson_text", settings, kind=KIND_STORY)

        lesson = Lesson.objects.filter(
            course=course, locale=course.locale, slug=LESSON["slug"]
        ).first()
        if lesson is None:
            story = CompositionPage.objects.create(
                key=f"lesson-{course.slug}-{LESSON['slug']}-{course.locale}"[:120],
                kind=KIND_STORY,
                locale=course.locale,
                title=LESSON["title"],
                status="draft",
            )
            self._write_blocks(story, settings)
            lesson = Lesson.objects.create(
                course=course,
                chapter=chapter,
                locale=course.locale,
                slug=LESSON["slug"],
                title=LESSON["title"],
                position=LESSON["position"],
                minutes=LESSON["minutes"],
                source_ref=LESSON["source_ref"],
                summary=LESSON["summary"],
                objectives=LESSON["objectives"],
                story=story,
                status="draft",
            )
            self.stdout.write(f"lesson {lesson.slug}: created")
        elif force and lesson.story is not None:
            self._write_blocks(lesson.story, settings)
            self.stdout.write(f"lesson {lesson.slug}: story replaced")
        else:
            self.stdout.write(f"lesson {lesson.slug}: kept")

    @staticmethod
    def _write_blocks(story: CompositionPage, settings: dict) -> None:
        story.sections.all().delete()
        section = CompositionSection.objects.create(page=story, position=0, layout="1col", ratio="")
        CompositionBlock.objects.create(
            section=section, position=0, block_type="lesson_text", settings=settings
        )
