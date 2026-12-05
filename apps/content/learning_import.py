"""Import an LMD Bundle v2 into a course and its other-language sibling (Learning v2 B1-04).

``plan_import`` checks a bundle against the database and says, per chapter and
lesson, what a commit would do. ``commit_import`` applies it in one transaction.
Lessons are written as drafts; a published lesson is ``blocked`` (its metadata
is served from the row, so editing it would change the live site at once —
revert it to draft first).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import NAMESPACE_URL, UUID, uuid5

from django.db import transaction

from apps.composition.blocks import KIND_STORY
from apps.composition.lmd_bundle import LOCALES, BundleCheck, LessonResult, check_bundle
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import Chapter, Course, GlossaryTerm, Lesson, LessonKind

_SIBLING_FIELDS = (
    "course_kind",
    "source_title",
    "source_authors",
    "source_edition",
    "institution",
    "term",
    "level",
    "course_format",
    "availability",
    "license",
)


@dataclass
class ImportPlan:
    check: BundleCheck
    courses: dict[str, Course | None]
    actions: dict[tuple[str, str], str]
    ids: dict[tuple[str, str], dict]
    course_error: str = ""

    @property
    def has_warnings(self) -> bool:
        return any(lesson.warnings for lesson in self.check.lessons)

    @property
    def blocked(self) -> list[str]:
        return [slug for (kind, slug), act in self.actions.items() if act == "blocked"]

    def report(self) -> dict:
        data = self.check.report(self.actions, self.ids)
        if self.course_error:
            data["ok"] = False
            data["errors"].append(
                {"code": "COURSE_MISMATCH", "locale": None, "line": 1, "message": self.course_error}
            )
        return data


def course_pair(course: Course) -> dict[str, Course | None]:
    """The course and its other-locale sibling (same translation key, else same slug)."""
    pair: dict[str, Course | None] = {loc: None for loc in LOCALES}
    pair[course.locale] = course
    siblings = Course.objects.exclude(pk=course.pk).filter(locale__in=LOCALES)
    if course.translation_key:
        siblings = siblings.filter(translation_key=course.translation_key)
    else:
        siblings = siblings.filter(slug=course.slug)
    for sibling in siblings:
        pair[sibling.locale] = sibling
    return pair


def _lesson_body(lesson: Lesson) -> str | None:
    if lesson.story_id is None:
        return None
    block = (
        CompositionBlock.objects.filter(section__page_id=lesson.story_id, block_type="lesson_text")
        .order_by("section__position", "position")
        .first()
    )
    return (block.settings or {}).get("lmd") if block else None


def _lesson_fields(result: LessonResult, locale: str, position: int) -> dict:
    meta = result.meta
    part = result.titles.get(locale) or {}
    objectives = part.get("objectives") or []
    if isinstance(objectives, list):
        objectives = "\n".join(str(o).strip() for o in objectives if str(o).strip())
    kind = str(meta.get("kind") or LessonKind.LESSON)
    return {
        "title": str(part.get("title") or "").strip()[:300],
        "summary": str(part.get("summary") or "").strip(),
        "objectives": str(objectives),
        "position": position,
        "lesson_kind": kind if kind in LessonKind.values else LessonKind.LESSON,
        "minutes": int(meta["minutes"]) if str(meta.get("minutes") or "").isdigit() else None,
        "source_ref": str(meta.get("source_ref") or "").strip()[:200],
        "concepts": _slugs(meta.get("concepts")),
    }


def _slugs(value) -> list[str]:
    items = value if isinstance(value, list) else ([value] if value else [])
    return [str(v).strip() for v in items if str(v).strip()]


def _requires(row: Lesson) -> list[str]:
    return sorted(row.requires.values_list("slug", flat=True))


def _positions(check: BundleCheck) -> dict[str, int]:
    counters: dict[str, int] = {}
    out: dict[str, int] = {}
    for lesson in check.lessons:
        out[lesson.slug] = counters.get(lesson.chapter, 0)
        counters[lesson.chapter] = out[lesson.slug] + 1
    return out


def plan_import(course: Course, text: str, update_published: bool = False) -> ImportPlan:
    """``update_published`` (operator command only) plans updates to published lessons."""
    courses = course_pair(course)
    known_chapters: set[str] = set()
    known_lessons: set[str] = set()
    for c in courses.values():
        if c is not None:
            known_chapters |= set(c.chapters.values_list("slug", flat=True))
            known_lessons |= set(c.lessons.values_list("slug", flat=True))
    check = check_bundle(text, known_chapters, known_lessons)
    plan = ImportPlan(check, courses, {}, {})
    if check.bundle is None:
        return plan
    wanted = str(check.bundle.meta.get("course") or "")
    if wanted and wanted != course.slug:
        plan.course_error = f"bundle is for course '{wanted}', not '{course.slug}'"

    for ch in check.bundle.chapters:
        slug = str(ch.meta.get("slug") or "")
        states = []
        for loc in check.bundle.locales:
            c = courses.get(loc)
            row = c.chapters.filter(slug=slug).first() if c else None
            part = ch.parts.get(loc)
            if row is None:
                states.append("create")
            elif part and (
                row.title != str(part.meta.get("title") or "").strip()
                or row.summary != str(part.meta.get("summary") or "").strip()
                or row.position != int(ch.meta.get("position") or 0)
                or row.source_ref != str(ch.meta.get("source_ref") or "").strip()
            ):
                states.append("update")
            else:
                states.append("unchanged")
        plan.actions[("chapter", slug)] = _combine(states)

    positions = _positions(check)
    for lesson in check.lessons:
        states = []
        for loc in check.bundle.locales:
            c = courses.get(loc)
            row = c.lessons.filter(slug=lesson.slug).first() if c else None
            plan.ids[(lesson.slug, loc)] = {
                "id": row.pk if row else None,
                "status": row.status if row else None,
            }
            if row is None:
                states.append("create")
                continue
            if row.status == "published" and not update_published:
                states.append("blocked")
                continue
            fields = _lesson_fields(lesson, loc, positions[lesson.slug])
            same = all(getattr(row, k) == v for k, v in fields.items())
            same = same and (row.chapter.slug if row.chapter else "") == lesson.chapter
            same = same and _requires(row) == sorted(_slugs(lesson.meta.get("requires")))
            same = same and _lesson_body(row) == lesson.bodies.get(loc)
            states.append("unchanged" if same else "update")
        plan.actions[("lesson", lesson.slug)] = _combine(states)
    return plan


def _combine(states: list[str]) -> str:
    for state in ("blocked", "create", "update"):
        if state in states:
            return state
    return "unchanged"


def _key(identity: str, rows) -> UUID:
    keys = {r.translation_key for r in rows if r is not None and r.translation_key}
    return next(iter(keys), None) or uuid5(NAMESPACE_URL, identity)


def _write_story(story: CompositionPage, lmd: str) -> None:
    story.sections.all().delete()
    section = CompositionSection.objects.create(page=story, position=0, layout="1col", ratio="")
    CompositionBlock.objects.create(
        section=section, position=0, block_type="lesson_text", settings={"lmd": lmd}
    )


def _story(course: Course, slug: str, locale: str, title: str) -> CompositionPage:
    story, _ = CompositionPage.objects.get_or_create(
        key=f"lesson-{course.slug}-{slug}-{locale}"[:120],
        defaults={"kind": KIND_STORY, "locale": locale, "title": title, "status": "draft"},
    )
    return story


def _sibling(course: Course, locale: str) -> Course:
    if not course.translation_key:
        course.translation_key = uuid5(
            NAMESPACE_URL, f"https://tahamohamadi.ir/education/{course.slug}/"
        )
        course.save(update_fields=["translation_key"])
    return Course.objects.create(
        locale=locale,
        slug=course.slug,
        title=course.title,
        status="draft",
        translation_key=course.translation_key,
        **{f: getattr(course, f) for f in _SIBLING_FIELDS},
    )


@transaction.atomic
def commit_import(course: Course, plan: ImportPlan) -> dict[str, int]:
    """Apply a clean plan. Callers must refuse plans with errors or blocked lessons."""
    check = plan.check
    assert check.bundle is not None and check.ok and not plan.blocked
    courses = dict(plan.courses)
    counts = {"chapters": 0, "lessons": 0, "courses": 0}
    for loc in check.bundle.locales:
        if courses.get(loc) is None:
            courses[loc] = _sibling(course, loc)
            counts["courses"] += 1

    chapters: dict[tuple[str, str], Chapter] = {}
    for loc in check.bundle.locales:
        c = courses[loc]
        for ch in c.chapters.all():
            chapters[(loc, ch.slug)] = ch
    for ch in check.bundle.chapters:
        slug = str(ch.meta["slug"])
        if plan.actions.get(("chapter", slug)) == "unchanged":
            continue
        for loc in check.bundle.locales:
            part = ch.parts[loc].meta
            fields = {
                "title": str(part.get("title") or "").strip()[:300],
                "summary": str(part.get("summary") or "").strip(),
                "position": int(ch.meta.get("position") or 0),
                "source_ref": str(ch.meta.get("source_ref") or "").strip()[:200],
            }
            row, _ = Chapter.objects.update_or_create(
                course=courses[loc], slug=slug, defaults=fields
            )
            chapters[(loc, slug)] = row
        counts["chapters"] += 1

    positions = _positions(check)
    written: list[tuple[Lesson, LessonResult]] = []
    for lesson in check.lessons:
        if plan.actions.get(("lesson", lesson.slug)) == "unchanged":
            continue
        rows = {
            loc: courses[loc].lessons.filter(slug=lesson.slug).first()
            for loc in check.bundle.locales
        }
        key = _key(
            f"https://tahamohamadi.ir/education/{course.slug}/lessons/{lesson.slug}/",
            rows.values(),
        )
        for loc in check.bundle.locales:
            c = courses[loc]
            fields = _lesson_fields(lesson, loc, positions[lesson.slug])
            fields["chapter"] = chapters[(loc, lesson.chapter)]
            row = rows[loc]
            if row is None:
                story = _story(c, lesson.slug, loc, fields["title"])
                row = Lesson.objects.create(
                    course=c,
                    locale=loc,
                    slug=lesson.slug,
                    story=story,
                    status="draft",
                    translation_key=key,
                    **fields,
                )
            else:
                for k, v in fields.items():
                    setattr(row, k, v)
                row.translation_key = row.translation_key or key
                if row.story is None:
                    row.story = _story(c, lesson.slug, loc, fields["title"])
                row.save()
            _write_story(row.story, lesson.bodies[loc])
            written.append((row, lesson))
        counts["lessons"] += 1
    # Glossary terms: one row per locale course, the other language as term_alt.
    counts["glossary"] = 0
    other = {"fa": "en", "en": "fa"}
    for term in check.bundle.glossary:
        slug = str(term["slug"])
        for loc in check.bundle.locales:
            GlossaryTerm.objects.update_or_create(
                course=courses[loc],
                slug=slug,
                defaults={
                    "term": str(term.get(loc) or "").strip()[:200],
                    "term_alt": str(term.get(other[loc]) or "").strip()[:200],
                    "definition": str(term.get(f"def_{loc}") or "").strip(),
                },
            )
        counts["glossary"] += 1
    # Prerequisites last, once every lesson of the bundle exists.
    for row, lesson in written:
        wanted = _slugs(lesson.meta.get("requires"))
        row.requires.set(Lesson.objects.filter(course=row.course, slug__in=wanted))
    return counts


def publish_lesson(item: Lesson, user=None, ip: str = "") -> None:
    """Publish one lesson the way the admin does: lifecycle transition, story
    status and a fresh publication snapshot. A lesson that is already published
    only gets a new snapshot (its text may have changed).

    Callers hold a transaction and, for concurrent use, a row lock.
    """
    from apps.api.admin_content import _record_publication_snapshot
    from apps.content.services.lifecycle import transition_item

    if item.status != "published":
        transition_item(
            item,
            entity="lesson",
            to_status="published",
            reason="publish-pair",
            scheduled_for=None,
            user=user,
            ip=ip,
        )
    story = item.story
    if story is not None and story.status != "published":
        story.status = "published"
        story.published_at = story.published_at or item.published_at
        story.save(update_fields=["status", "published_at"])
    _record_publication_snapshot(item, "lesson", user=user)
