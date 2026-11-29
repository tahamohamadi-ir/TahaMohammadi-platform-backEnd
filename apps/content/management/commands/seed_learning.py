"""Seed the Learning course: chapters and lessons from LMD files (Learning plan C-L02).

Creates the "Elementary Linear Algebra" course in the selected locale with its chapters and
lessons, each lesson a story with one ``lesson_text`` block read from
``tests/fixtures/learning/*.lmd``. New records are created as ``draft``.
Existing lesson content is preserved unless ``--force`` is given. Matching
English and Persian records share a translation key for the language switcher.

``--publish`` publishes the course and every seeded lesson the way the admin
does: status, ``published_at`` and a publication snapshot for the record and
its story. Already-published records get a fresh snapshot only with --force.

For a local or test database only; production content is edited in the admin
or imported as an LMD bundle (``lmd_bundle_import`` / the import API).

Usage: python manage.py seed_learning [--locale {fa,en}] [--force] [--publish]
"""

from __future__ import annotations

from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import QuerySet
from django.utils import timezone

from apps.composition.blocks import KIND_STORY, validate_block_settings
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import Chapter, Course, Lesson

# Local and test data only (Learning v2 C1-04): new lessons go in as bundles.
SEEDS = Path(__file__).resolve().parents[4] / "tests" / "fixtures" / "learning"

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

EN_COURSE = {
    "locale": "en",
    "title": "Elementary Linear Algebra",
    "description": (
        "Linear algebra study notes in chapter order, with worked examples, "
        "practice problems, and interactive diagrams."
    ),
    "course_language": "en",
}

EN_CHAPTER_TITLES = {
    "ch1": "Systems of Linear Equations",
    "ch2": "Matrices",
    "ch3": "Determinants",
    "ch4": "Vector Spaces",
}

EN_LESSONS = {
    "linear-systems": (
        "Linear Equations and Linear Systems",
        "Linear equations, solution sets, and the three possible outcomes of a system.",
        "Recognize linear equations\n"
        "Describe a solution set using a parameter\n"
        "Determine whether a system has one solution, no solution, or infinitely many",
    ),
    "elimination": (
        "Equivalent Systems and Gaussian Elimination",
        "Row echelon form, back substitution, and elementary operations that preserve solutions.",
        "Solve an echelon system by back substitution\n"
        "Apply the three elementary operations\n"
        "Solve a system of three variables by Gaussian elimination",
    ),
    "gauss-jordan": (
        "Augmented Matrices and Gauss–Jordan Elimination",
        "Represent a system as a matrix and read its solutions from reduced row echelon form.",
        "Write the augmented matrix of a system\n"
        "Distinguish row echelon form from reduced row echelon form\n"
        "Use Gauss–Jordan elimination to classify and solve a linear system",
    ),
    "matrix-operations": (
        "Matrix Operations",
        "Addition, scalar multiplication, matrix multiplication, and systems in Ax = b form.",
        "Add and scale matrices\n"
        "Determine whether a matrix product is defined and compute it\n"
        "Write a linear system as Ax = b",
    ),
    "matrix-properties": (
        "Properties of Matrix Operations and the Transpose",
        "Properties of matrix arithmetic, where scalar rules fail, and how the transpose works.",
        "Apply the properties of matrix addition and multiplication\n"
        "Recognize noncommutative multiplication and zero products\n"
        "Compute a transpose and apply its properties",
    ),
    "matrix-inverse": (
        "The Inverse of a Matrix",
        "Invertibility, the 2 × 2 inverse formula, Gauss–Jordan elimination, and solving systems.",
        "Determine whether a matrix is invertible\n"
        "Find inverses using the 2 × 2 formula and Gauss–Jordan elimination\n"
        "Solve Ax = b using x = A⁻¹b",
    ),
    "elementary-matrices": (
        "Elementary Matrices and LU Factorization",
        "Represent row operations by matrix multiplication and solve systems using A = LU.",
        "Construct the elementary matrix for a row operation\n"
        "Find the inverse of an elementary matrix\n"
        "Factor a matrix as LU and use the factors to solve a system",
    ),
    "linear-combinations": (
        "Linear Combinations",
        "Combine vectors with scalar coefficients and determine whether a target can be reached.",
        "Determine whether a vector is a linear combination of other vectors\n"
        "Find coefficients by solving a linear system",
    ),
    "det-2x2": (
        "The 2 × 2 Determinant and Its Geometric Meaning",
        "The determinant of a 2 × 2 matrix, parallelogram area, and the zero determinant.",
        "Compute a 2 × 2 determinant without sign errors\n"
        "Read the determinant as an area\n"
        "Connect a zero determinant with a singular matrix",
    ),
    "cofactor-expansion": (
        "Minors, Cofactors and Laplace Expansion",
        "Determinants of larger matrices by cofactor expansion, Sarrus' rule and triangular matrices.",  # noqa: E501
        "Compute minors and cofactors\n"
        "Expand along the best row or column\n"
        "Use Sarrus for 3 × 3 and the diagonal product for triangular matrices",
    ),
    "det-row-operations": (
        "Row Operations and the Determinant",
        "How each row operation changes the determinant, computing by row reduction, and spotting a zero determinant.",  # noqa: E501
        "Know the effect of the three row operations\n"
        "Compute a determinant by making the matrix triangular\n"
        "Recognize an obviously zero determinant",
    ),
    "det-properties": (
        "Properties of Determinants",
        "The determinant of a product, scalar multiples, inverse and transpose, and the invertibility test.",  # noqa: E501
        "Use det(AB) = det A · det B\n"
        "Compute det(cA), det(A⁻¹) and det(Aᵀ)\n"
        "Decide invertibility with the determinant",
    ),
    "det-applications": (
        "Applications: Adjugate, Cramer's Rule and Area",
        "The adjugate and the inverse, Cramer's rule, and triangle area and collinearity with determinants.",  # noqa: E501
        "Build the adjugate matrix\n"
        "Solve a system with Cramer's rule\n"
        "Compute areas and test collinearity",
    ),
}


def _translation_key(records: QuerySet, identity: str) -> UUID:
    keys = set(records.exclude(translation_key=None).values_list("translation_key", flat=True))
    if len(keys) > 1:
        raise CommandError(f"Conflicting translation keys for {identity}.")
    key = next(iter(keys), None) or uuid5(NAMESPACE_URL, identity)
    records.filter(translation_key=None).update(translation_key=key)
    return key


class Command(BaseCommand):
    help = "Create (and optionally publish) the Learning course, its chapters and lessons."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--locale", choices=("fa", "en"), default="fa", help="Course locale to seed."
        )
        parser.add_argument(
            "--force", action="store_true", help="Replace lesson story blocks and metadata."
        )
        parser.add_argument(
            "--publish", action="store_true", help="Publish the course and seeded lessons."
        )

    @transaction.atomic
    def handle(self, *args, **options) -> None:
        force, publish = options["force"], options["publish"]
        locale = options["locale"]
        course_spec = COURSE | EN_COURSE if locale == "en" else COURSE
        course_identity = f"https://tahamohamadi.ir/education/{course_spec['slug']}/"
        course_rows = Course.objects.filter(slug=course_spec["slug"], locale__in=("fa", "en"))
        course_key = _translation_key(course_rows, course_identity)
        course, created = Course.objects.get_or_create(
            locale=locale,
            slug=course_spec["slug"],
            defaults={k: v for k, v in course_spec.items() if k not in ("locale", "slug")}
            | {"status": "draft", "translation_key": course_key},
        )
        if not created and force:
            course.description = course_spec["description"]
            course.save(update_fields=["description"])
        self.stdout.write(f"course {course.slug}: {'created' if created else 'kept'}")

        chapters: dict[str, Chapter] = {}
        for spec in CHAPTERS:
            defaults = {k: v for k, v in spec.items() if k != "slug"}
            if locale == "en":
                defaults["title"] = EN_CHAPTER_TITLES[spec["slug"]]
            chapter, made = Chapter.objects.get_or_create(
                course=course,
                slug=spec["slug"],
                defaults=defaults,
            )
            chapters[spec["slug"]] = chapter
            self.stdout.write(f"chapter {chapter.slug}: {'created' if made else 'kept'}")

        lessons: list[Lesson] = []
        for spec in LESSONS:
            slug = spec["slug"]
            fields = {k: spec[k] for k in _LESSON_FIELDS}
            filename = spec["file"]
            if locale == "en":
                fields["title"], fields["summary"], fields["objectives"] = EN_LESSONS[slug]
                filename = f"{slug}.en.lmd"
            settings = {"lmd": (SEEDS / filename).read_text(encoding="utf-8")}
            validate_block_settings("lesson_text", settings, kind=KIND_STORY)
            lesson_rows = Lesson.objects.filter(course__in=course_rows, slug=slug)
            lesson_key = _translation_key(lesson_rows, f"{course_identity}lessons/{slug}/")
            lesson = lesson_rows.filter(course=course, locale=locale).first()
            if lesson is None:
                story = CompositionPage.objects.create(
                    key=f"lesson-{course.slug}-{spec['slug']}-{course.locale}"[:120],
                    kind=KIND_STORY,
                    locale=course.locale,
                    title=fields["title"],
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
                    translation_key=lesson_key,
                    **fields,
                )
                self.stdout.write(f"lesson {lesson.slug}: created")
            elif force:
                for key, value in fields.items():
                    setattr(lesson, key, value)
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
