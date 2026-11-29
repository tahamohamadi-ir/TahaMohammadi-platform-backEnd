"""Seed the Learning course: chapters and lessons from LMD files (Learning plan C-L02).

Creates the "Elementary linear algebra" course (Persian) with its chapters and
lessons, each lesson a story with one ``lesson_text`` block read from
``apps/content/seeds/learning/*.lmd``. New records are created as ``draft``.
Existing records are left untouched unless ``--force`` is given, which
replaces lesson story blocks and lesson metadata.

``--publish`` publishes the course and every seeded lesson the way the admin
does: status, ``published_at`` and a publication snapshot for the record and
its story. Already-published records get a fresh snapshot only with --force.

Usage: python manage.py seed_learning [--force] [--publish]
"""

from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.composition.blocks import KIND_STORY, validate_block_settings
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import Chapter, Course, Lesson

SEEDS = Path(__file__).resolve().parents[2] / "seeds" / "learning"

COURSE = {
    "slug": "elementary-linear-algebra",
    "locale": "fa",
    "title": "جبر خطی مقدماتی",
    "description": (
        "یادداشت‌های درسی جبر خطی، از اول و به ترتیب فصل‌ها، با مثال حل‌شده، تمرین و صفحه‌های تعاملی."
    ),
    "course_kind": "study",
    "source_title": "Elementary Linear Algebra",
    "source_authors": "Ron Larson",
    "source_edition": "8",
    "course_language": "fa",
    "course_format": "self_paced",
    "license": "all-rights-reserved",
}

CHAPTERS = [
    {
        "slug": "ch1",
        "title": "دستگاه‌های معادلات خطی",
        "position": 1,
        "source_ref": "Larson 8e, Ch. 1",
    },
    {
        "slug": "ch2",
        "title": "ماتریس‌ها",
        "position": 2,
        "source_ref": "Larson 8e, Ch. 2",
    },
    {
        "slug": "ch3",
        "title": "دترمینان‌ها",
        "position": 3,
        "source_ref": "Larson 8e, Ch. 3",
    },
    {
        "slug": "ch4",
        "title": "فضاهای برداری",
        "position": 4,
        "source_ref": "Larson 8e, Ch. 4",
    },
]

# Positions are zero-based inside a chapter: position 0 is lesson 1.
LESSONS = [
    {
        "chapter": "ch1",
        "slug": "linear-systems",
        "title": "معادلهٔ خطی و دستگاه خطی",
        "position": 0,
        "minutes": 25,
        "source_ref": "§1.1",
        "summary": "معادلهٔ خطی، مجموعهٔ جواب و سه حالتِ هر دستگاه: یک جواب، هیچ، بی‌نهایت.",
        "objectives": (
            "تشخیص معادلهٔ خطی\n"
            "نوشتن مجموعهٔ جواب با پارامتر\n"
            "تشخیص اینکه دستگاه یک جواب، هیچ جواب یا بی‌نهایت جواب دارد"
        ),
        "file": "linear-systems.fa.lmd",
    },
    {
        "chapter": "ch1",
        "slug": "elimination",
        "title": "دستگاه‌های هم‌ارز و حذف گاوسی",
        "position": 1,
        "minutes": 30,
        "source_ref": "§1.1–1.2",
        "summary": "شکل پله‌ای، جایگذاری پسرو و سه عمل مقدماتی که جواب‌ها را عوض نمی‌کنند.",
        "objectives": (
            "حل دستگاه پله‌ای با جایگذاری پسرو\n"
            "به‌کار بردن سه عمل مقدماتی\n"
            "حل دستگاه سه‌مجهولی با حذف گاوسی"
        ),
        "file": "elimination.fa.lmd",
    },
    {
        "chapter": "ch1",
        "slug": "gauss-jordan",
        "title": "ماتریس افزوده و حذف گاوس–جردن",
        "position": 2,
        "minutes": 30,
        "source_ref": "§1.2",
        "summary": "نوشتن دستگاه به‌صورت ماتریس، شکل پله‌ای سطری و خواندن جواب از سطر آخر.",
        "objectives": (
            "نوشتن ماتریس افزودهٔ یک دستگاه\n"
            "تشخیص شکل پله‌ای و پله‌ای کاهش‌یافته\n"
            "حل دستگاه با گاوس–جردن و تشخیص بی‌جواب یا بی‌نهایت جواب"
        ),
        "file": "gauss-jordan.fa.lmd",
    },
    {
        "chapter": "ch2",
        "slug": "matrix-operations",
        "title": "عملیات روی ماتریس‌ها",
        "position": 0,
        "minutes": 30,
        "source_ref": "§2.1",
        "summary": "جمع، ضرب اسکالر و ضرب دو ماتریس، و نوشتن دستگاه به شکل Ax = b.",
        "objectives": (
            "جمع و ضرب اسکالر ماتریس‌ها\n"
            "ضرب دو ماتریس و تشخیص اینکه کی تعریف شده است\n"
            "نوشتن دستگاه خطی به شکل Ax = b"
        ),
        "file": "matrix-operations.fa.lmd",
    },
    {
        "chapter": "ch2",
        "slug": "matrix-properties",
        "title": "ویژگی‌های عملیات ماتریسی و ترانهاده",
        "position": 1,
        "minutes": 25,
        "source_ref": "§2.2",
        "summary": "کدام قاعده‌های عددها برای ماتریس‌ها می‌ماند، کدام نه، و ترانهاده.",
        "objectives": (
            "به‌کار بردن ویژگی‌های جمع و ضرب\n"
            "شناختن جابه‌جایی‌نبودن ضرب و حاصل‌ضرب صفر\n"
            "محاسبهٔ ترانهاده و ویژگی‌هایش"
        ),
        "file": "matrix-properties.fa.lmd",
    },
    {
        "chapter": "ch2",
        "slug": "matrix-inverse",
        "title": "معکوس ماتریس",
        "position": 2,
        "minutes": 30,
        "source_ref": "§2.3",
        "summary": "وارون‌پذیری، معکوس ۲×۲، معکوس با گاوس–جردن و حل دستگاه با معکوس.",
        "objectives": (
            "تشخیص وارون‌پذیری\nمحاسبهٔ معکوس ۲×۲ و معکوس با گاوس–جردن\nحل Ax = b با x = A⁻¹b"
        ),
        "file": "matrix-inverse.fa.lmd",
    },
    {
        "chapter": "ch2",
        "slug": "elementary-matrices",
        "title": "ماتریس‌های مقدماتی و تجزیهٔ LU",
        "position": 3,
        "minutes": 30,
        "source_ref": "§2.4",
        "summary": "هر عمل سطری یک ضرب ماتریسی است؛ و حل سریع دستگاه‌ها با A = LU.",
        "objectives": (
            "ساختن ماتریس مقدماتیِ یک عمل سطری\n"
            "پیدا کردن معکوس ماتریس مقدماتی\n"
            "تجزیهٔ LU و حل دستگاه با آن"
        ),
        "file": "elementary-matrices.fa.lmd",
    },
    {
        "chapter": "ch3",
        "slug": "det-2x2",
        "title": "دترمینان ۲×۲ و معنای هندسی",
        "position": 0,
        "minutes": 20,
        "source_ref": "§3.1",
        "summary": "دترمینان یک ماتریس ۲×۲، مساحت متوازی‌الاضلاع و دترمینان صفر.",
        "objectives": (
            "محاسبهٔ دترمینان ۲×۲ بدون خطای علامت\n"
            "تفسیر دترمینان به‌عنوان مساحت\n"
            "ربط دادن دترمینان صفر به تکین بودن"
        ),
        "file": "det-2x2.fa.lmd",
    },
    {
        "chapter": "ch3",
        "slug": "cofactor-expansion",
        "title": "مینور، کوفاکتور و بسط لاپلاس",
        "position": 1,
        "minutes": 30,
        "source_ref": "§3.1",
        "summary": "دترمینان ماتریس‌های بزرگ با بسط کوفاکتوری، روش ساروس و ماتریس‌های مثلثی.",
        "objectives": (
            "محاسبهٔ مینور و کوفاکتور\n"
            "بسط لاپلاس روی بهترین سطر یا ستون\n"
            "ساروس برای ۳×۳ و دترمینان ماتریس مثلثی"
        ),
        "file": "cofactor-expansion.fa.lmd",
    },
    {
        "chapter": "ch3",
        "slug": "det-row-operations",
        "title": "عملیات سطری و دترمینان",
        "position": 2,
        "minutes": 30,
        "source_ref": "§3.2",
        "summary": "اثر هر عمل سطری بر دترمینان، محاسبه با کاهش سطری و تشخیص دترمینان صفر.",
        "objectives": (
            "دانستن اثر سه عمل سطری\nمحاسبهٔ دترمینان با مثلثی کردن\nتشخیص آشکار دترمینان صفر"
        ),
        "file": "det-row-operations.fa.lmd",
    },
    {
        "chapter": "ch3",
        "slug": "det-properties",
        "title": "ویژگی‌های دترمینان",
        "position": 3,
        "minutes": 25,
        "source_ref": "§3.3",
        "summary": "دترمینان حاصل‌ضرب، ضرب در عدد، معکوس و ترانهاده، و شرط وارون‌پذیری.",
        "objectives": (
            "به‌کار بردن det(AB) = det A · det B\n"
            "محاسبهٔ det(cA)، det(A⁻¹) و det(Aᵀ)\n"
            "تشخیص وارون‌پذیری با دترمینان"
        ),
        "file": "det-properties.fa.lmd",
    },
    {
        "chapter": "ch3",
        "slug": "det-applications",
        "title": "کاربردها: الحاقی، کرامر و مساحت",
        "position": 4,
        "minutes": 30,
        "source_ref": "§3.4",
        "summary": "ماتریس الحاقی و معکوس، قاعدهٔ کرامر، و مساحت مثلث و هم‌خطی با دترمینان.",
        "objectives": ("ساختن ماتریس الحاقی\nحل دستگاه با قاعدهٔ کرامر\nمحاسبهٔ مساحت و آزمون هم‌خطی"),
        "file": "det-applications.fa.lmd",
    },
    {
        "chapter": "ch4",
        "slug": "linear-combinations",
        "title": "ترکیب خطی",
        "position": 2,
        "minutes": 20,
        "source_ref": "§4.1",
        "summary": "ترکیب خطی چیست، چطور ضریب‌ها را پیدا کنیم و چه وقت هیچ ضریبی وجود ندارد.",
        "objectives": (
            "تشخیص اینکه یک بردار ترکیب خطی بردارهای دیگر هست یا نه\n"
            "پیدا کردن ضریب‌ها با حل یک دستگاه خطی"
        ),
        "file": "linear-combinations.fa.lmd",
    },
]

_LESSON_FIELDS = ("title", "position", "minutes", "source_ref", "summary", "objectives")


class Command(BaseCommand):
    help = "Create (and optionally publish) the Learning course, its chapters and lessons."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--force", action="store_true", help="Replace lesson story blocks and metadata."
        )
        parser.add_argument(
            "--publish", action="store_true", help="Publish the course and seeded lessons."
        )

    @transaction.atomic
    def handle(self, *args, **options) -> None:
        force, publish = options["force"], options["publish"]
        course, created = Course.objects.get_or_create(
            locale=COURSE["locale"],
            slug=COURSE["slug"],
            defaults={k: v for k, v in COURSE.items() if k not in ("locale", "slug")}
            | {"status": "draft"},
        )
        if not created and force:
            course.description = COURSE["description"]
            course.save(update_fields=["description"])
        self.stdout.write(f"course {course.slug}: {'created' if created else 'kept'}")

        chapters: dict[str, Chapter] = {}
        for spec in CHAPTERS:
            chapter, made = Chapter.objects.get_or_create(
                course=course,
                slug=spec["slug"],
                defaults={k: v for k, v in spec.items() if k != "slug"},
            )
            chapters[spec["slug"]] = chapter
            self.stdout.write(f"chapter {chapter.slug}: {'created' if made else 'kept'}")

        lessons: list[Lesson] = []
        for spec in LESSONS:
            settings = {"lmd": (SEEDS / spec["file"]).read_text(encoding="utf-8")}
            validate_block_settings("lesson_text", settings, kind=KIND_STORY)
            lesson = Lesson.objects.filter(
                course=course, locale=course.locale, slug=spec["slug"]
            ).first()
            if lesson is None:
                story = CompositionPage.objects.create(
                    key=f"lesson-{course.slug}-{spec['slug']}-{course.locale}"[:120],
                    kind=KIND_STORY,
                    locale=course.locale,
                    title=spec["title"],
                    status="draft",
                )
                self._write_blocks(story, settings)
                lesson = Lesson.objects.create(
                    course=course,
                    chapter=chapters[spec["chapter"]],
                    locale=course.locale,
                    slug=spec["slug"],
                    story=story,
                    status="draft",
                    **{k: spec[k] for k in _LESSON_FIELDS},
                )
                self.stdout.write(f"lesson {lesson.slug}: created")
            elif force:
                for key in _LESSON_FIELDS:
                    setattr(lesson, key, spec[key])
                lesson.chapter = chapters[spec["chapter"]]
                lesson.save()
                if lesson.story is not None:
                    self._write_blocks(lesson.story, settings)
                self.stdout.write(f"lesson {lesson.slug}: updated")
            else:
                self.stdout.write(f"lesson {lesson.slug}: kept")
            lessons.append(lesson)

        if publish:
            self._publish(course, "course", force)
            for lesson in lessons:
                self._publish(lesson, "lesson", force)

    def _publish(self, item, entity: str, force: bool) -> None:
        from apps.api.admin_content import _record_publication_snapshot

        if item.status == "published" and not force:
            self.stdout.write(f"{entity} {item.slug}: already published")
            return
        now = timezone.now()
        story = getattr(item, "story", None)
        if story is not None and story.status != "published":
            story.status = "published"
            story.save(update_fields=["status"])
        item.status = "published"
        item.published_at = item.published_at or now
        item.save()
        _record_publication_snapshot(item, entity)
        self.stdout.write(f"{entity} {item.slug}: published")

    @staticmethod
    def _write_blocks(story: CompositionPage, settings: dict) -> None:
        story.sections.all().delete()
        section = CompositionSection.objects.create(page=story, position=0, layout="1col", ratio="")
        CompositionBlock.objects.create(
            section=section, position=0, block_type="lesson_text", settings=settings
        )
