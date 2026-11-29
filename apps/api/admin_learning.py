"""Admin learning router — course chapters and glossary (Learning plan B-L01/A-L01).

Endpoints (mounted at ``/api/v1/admin/learning``):
- GET    /courses/{course_id}/chapters           -> ordered chapters with lesson counts
- POST   /courses/{course_id}/chapters           -> create a chapter
- POST   /courses/{course_id}/chapters/reorder   -> set the chapter order
- PATCH  /chapters/{chapter_id}                   -> edit a chapter
- DELETE /chapters/{chapter_id}                   -> delete an empty chapter
- GET    /courses/{course_id}/glossary           -> glossary terms
- POST   /courses/{course_id}/glossary           -> create a term
- PATCH  /glossary/{term_id}                      -> edit a term
- DELETE /glossary/{term_id}                      -> delete a term
"""

from __future__ import annotations

import re

from django.db import IntegrityError, transaction
from ninja import Field, Router, Schema

from apps.api.admin_common import NOT_FOUND, AdminError, _check_csrf, _require_admin_otp
from apps.composition.lmd import validate_lmd
from apps.content.models import Chapter, Course, GlossaryTerm

learning_router = Router(tags=["learning"])

_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class ChapterAdminOut(Schema):
    id: int
    courseId: int
    slug: str
    title: str
    summary: str
    sourceRef: str
    position: int
    lessonCount: int


class ChapterIn(Schema):
    slug: str
    title: str
    summary: str = ""
    sourceRef: str = ""
    position: int | None = None


class ChapterPatchIn(Schema):
    slug: str | None = None
    title: str | None = None
    summary: str | None = None
    sourceRef: str | None = None


class ReorderIn(Schema):
    ids: list[int] = Field(default_factory=list)


class TermOut(Schema):
    id: int
    courseId: int
    slug: str
    term: str
    termAlt: str
    definition: str


class TermIn(Schema):
    slug: str
    term: str
    termAlt: str = ""
    definition: str = ""


class TermPatchIn(Schema):
    slug: str | None = None
    term: str | None = None
    termAlt: str | None = None
    definition: str | None = None


def _course(course_id: int) -> Course:
    course = Course.objects.filter(pk=course_id).first()
    if course is None:
        raise AdminError(404, NOT_FOUND, f"Course {course_id} not found")
    return course


def _check_slug(slug: str) -> str:
    value = (slug or "").strip()
    if not _SLUG.match(value) or len(value) > 120:
        raise AdminError(
            400,
            "VALIDATION",
            "slug must be lowercase latin words joined by '-'.",
            fields={"fields": ["slug"]},
        )
    return value


def _check_title(value: str, key: str = "title", limit: int = 300) -> str:
    text = (value or "").strip()
    if not text or len(text) > limit:
        raise AdminError(
            400, "VALIDATION", f"{key} must be 1 to {limit} characters.", fields={"fields": [key]}
        )
    return text


def _check_lmd(value: str, key: str) -> str:
    issues = validate_lmd(value or "")
    if issues:
        raise AdminError(
            400, "VALIDATION", "; ".join(str(i) for i in issues[:5]), fields={"fields": [key]}
        )
    return value or ""


def _chapter_out(ch: Chapter) -> ChapterAdminOut:
    return ChapterAdminOut(
        id=ch.pk,
        courseId=ch.course_id,
        slug=ch.slug,
        title=ch.title,
        summary=ch.summary,
        sourceRef=ch.source_ref,
        position=ch.position,
        lessonCount=ch.lessons.count(),
    )


def _term_out(t: GlossaryTerm) -> TermOut:
    return TermOut(
        id=t.pk,
        courseId=t.course_id,
        slug=t.slug,
        term=t.term,
        termAlt=t.term_alt,
        definition=t.definition,
    )


@learning_router.get("/courses/{course_id}/chapters", response=list[ChapterAdminOut])
def list_chapters(request, course_id: int):
    _require_admin_otp(request)
    course = _course(course_id)
    return [_chapter_out(ch) for ch in course.chapters.order_by("position", "slug")]


@learning_router.post("/courses/{course_id}/chapters", response={201: ChapterAdminOut})
def create_chapter(request, course_id: int, body: ChapterIn):
    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    position = body.position
    if position is None:
        last = course.chapters.order_by("-position").first()
        position = (last.position + 1) if last else 0
    try:
        with transaction.atomic():
            ch = Chapter.objects.create(
                course=course,
                slug=_check_slug(body.slug),
                title=_check_title(body.title),
                summary=_check_lmd(body.summary, "summary"),
                source_ref=(body.sourceRef or "").strip()[:200],
                position=max(0, position),
            )
    except IntegrityError:
        raise AdminError(
            409, "DUPLICATE", "A chapter with this slug exists in the course."
        ) from None
    return 201, _chapter_out(ch)


@learning_router.post("/courses/{course_id}/chapters/reorder", response=list[ChapterAdminOut])
def reorder_chapters(request, course_id: int, body: ReorderIn):
    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    chapters = {ch.pk: ch for ch in course.chapters.all()}
    if sorted(body.ids) != sorted(chapters):
        raise AdminError(400, "VALIDATION", "ids must list every chapter of the course once.")
    with transaction.atomic():
        for index, pk in enumerate(body.ids):
            ch = chapters[pk]
            if ch.position != index:
                ch.position = index
                ch.save(update_fields=["position"])
    return [_chapter_out(ch) for ch in course.chapters.order_by("position", "slug")]


def _chapter(chapter_id: int) -> Chapter:
    ch = Chapter.objects.filter(pk=chapter_id).first()
    if ch is None:
        raise AdminError(404, NOT_FOUND, f"Chapter {chapter_id} not found")
    return ch


@learning_router.patch("/chapters/{chapter_id}", response=ChapterAdminOut)
def update_chapter(request, chapter_id: int, body: ChapterPatchIn):
    _require_admin_otp(request)
    _check_csrf(request)
    ch = _chapter(chapter_id)
    if body.slug is not None:
        ch.slug = _check_slug(body.slug)
    if body.title is not None:
        ch.title = _check_title(body.title)
    if body.summary is not None:
        ch.summary = _check_lmd(body.summary, "summary")
    if body.sourceRef is not None:
        ch.source_ref = body.sourceRef.strip()[:200]
    try:
        with transaction.atomic():
            ch.save()
    except IntegrityError:
        raise AdminError(
            409, "DUPLICATE", "A chapter with this slug exists in the course."
        ) from None
    return _chapter_out(ch)


@learning_router.delete("/chapters/{chapter_id}", response={204: None})
def delete_chapter(request, chapter_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    ch = _chapter(chapter_id)
    if ch.lessons.exists():
        raise AdminError(409, "IN_USE", "Move or delete the chapter's lessons first.")
    ch.delete()
    return 204, None


@learning_router.get("/courses/{course_id}/glossary", response=list[TermOut])
def list_terms(request, course_id: int):
    _require_admin_otp(request)
    course = _course(course_id)
    return [_term_out(t) for t in course.glossary.order_by("term")]


@learning_router.post("/courses/{course_id}/glossary", response={201: TermOut})
def create_term(request, course_id: int, body: TermIn):
    _require_admin_otp(request)
    _check_csrf(request)
    course = _course(course_id)
    try:
        with transaction.atomic():
            t = GlossaryTerm.objects.create(
                course=course,
                slug=_check_slug(body.slug),
                term=_check_title(body.term, "term", 200),
                term_alt=(body.termAlt or "").strip()[:200],
                definition=_check_lmd(body.definition, "definition"),
            )
    except IntegrityError:
        raise AdminError(409, "DUPLICATE", "A term with this slug exists in the course.") from None
    return 201, _term_out(t)


def _term(term_id: int) -> GlossaryTerm:
    t = GlossaryTerm.objects.filter(pk=term_id).first()
    if t is None:
        raise AdminError(404, NOT_FOUND, f"Term {term_id} not found")
    return t


@learning_router.patch("/glossary/{term_id}", response=TermOut)
def update_term(request, term_id: int, body: TermPatchIn):
    _require_admin_otp(request)
    _check_csrf(request)
    t = _term(term_id)
    if body.slug is not None:
        t.slug = _check_slug(body.slug)
    if body.term is not None:
        t.term = _check_title(body.term, "term", 200)
    if body.termAlt is not None:
        t.term_alt = body.termAlt.strip()[:200]
    if body.definition is not None:
        t.definition = _check_lmd(body.definition, "definition")
    try:
        with transaction.atomic():
            t.save()
    except IntegrityError:
        raise AdminError(409, "DUPLICATE", "A term with this slug exists in the course.") from None
    return _term_out(t)


@learning_router.delete("/glossary/{term_id}", response={204: None})
def delete_term(request, term_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    _term(term_id).delete()
    return 204, None
