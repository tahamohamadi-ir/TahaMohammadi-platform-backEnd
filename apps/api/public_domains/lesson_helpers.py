"""Shared lesson detail projection and single-request bulk course export (Wave 2A/4A)."""

from __future__ import annotations

from django.db.models import Prefetch
from django.http import HttpResponse
from ninja.errors import HttpError

from apps.access.content_filter import (
    access_out,
    check_detail_access,
    filter_items_for_request,
    mark_private_response,
    truncate_story_dict,
)
from apps.access.models import AccessMode, PreviewMode, TargetType
from apps.composition.projection import public_story_document
from apps.content.models import Course, Lesson


def build_lesson_neighbors(
    visible_siblings: list,
    lesson_pk: int,
    course_slug: str,
    work_ref_cls,
):
    current_idx = -1
    for idx, sib in enumerate(visible_siblings):
        if sib.pk == lesson_pk:
            current_idx = idx
            break
    prev_ref = None
    next_ref = None
    if current_idx > 0:
        prev_item = visible_siblings[current_idx - 1]
        prev_ref = work_ref_cls(
            family="lesson",
            id=str(prev_item.pk),
            locale=prev_item.locale,
            slug=prev_item.slug,
            title=prev_item.title,
            summary=(prev_item.summary or prev_item.title or "").strip(),
            routeFamily="education",
            courseSlug=course_slug,
        )
    if 0 <= current_idx < len(visible_siblings) - 1:
        next_item = visible_siblings[current_idx + 1]
        next_ref = work_ref_cls(
            family="lesson",
            id=str(next_item.pk),
            locale=next_item.locale,
            slug=next_item.slug,
            title=next_item.title,
            summary=(next_item.summary or next_item.title or "").strip(),
            routeFamily="education",
            courseSlug=course_slug,
        )
    return prev_ref, next_ref


def build_lesson_detail_payload(
    request,
    parent_course: Course,
    lesson: Lesson,
    visible_siblings: list,
    decision,
    *,
    schemas: dict,
    resolvers: dict,
):
    """Build a ``LessonDetailOut`` enforcing ADR-0014 redaction and ``first_n_blocks``."""
    prev_ref, next_ref = build_lesson_neighbors(
        visible_siblings, lesson.pk, parent_course.slug, schemas["WorkRefOut"]
    )
    preview_truncated = False
    if decision.allowed:
        story_doc = public_story_document(getattr(lesson, "story", None), lesson.locale)
        summary_text = lesson.summary or ""
        objectives_list = [
            line.strip()
            for line in (getattr(lesson, "objectives", "") or "").splitlines()
            if line.strip()
        ]
        resources = resolvers["related"](lesson)
    elif decision.preview_mode == PreviewMode.FIRST_N_BLOCKS:
        raw_story = public_story_document(getattr(lesson, "story", None), lesson.locale)
        story_doc, preview_truncated = truncate_story_dict(raw_story, decision.preview_blocks)
        summary_text = lesson.summary or ""
        objectives_list = [
            line.strip()
            for line in (getattr(lesson, "objectives", "") or "").splitlines()
            if line.strip()
        ]
        resources = []
    elif decision.preview_mode == PreviewMode.NONE:
        story_doc = None
        summary_text = ""
        objectives_list = []
        resources = []
    else:
        story_doc = None
        summary_text = lesson.summary or ""
        objectives_list = [
            line.strip()
            for line in (getattr(lesson, "objectives", "") or "").splitlines()
            if line.strip()
        ]
        resources = []

    seo = resolvers["seo"](lesson, context={"request": request})
    alternates = resolvers["alternates"](lesson)
    requires_slugs = resolvers["requires"](lesson, parent_course)

    return schemas["LessonDetailOut"](
        locale=lesson.locale,
        slug=lesson.slug,
        title=lesson.title,
        summary=summary_text,
        courseSlug=parent_course.slug,
        position=lesson.position,
        lessonKind=getattr(lesson, "lesson_kind", "") or "lesson",
        minutes=getattr(lesson, "minutes", None),
        sourceRef=getattr(lesson, "source_ref", "") or "",
        objectives=objectives_list,
        concepts=[str(c) for c in (getattr(lesson, "concepts", None) or []) if isinstance(c, str)],
        requires=requires_slugs,
        chapter=(
            schemas["ChapterRefOut"](
                slug=lesson.chapter.slug,
                title=lesson.chapter.title,
                position=lesson.chapter.position,
            )
            if getattr(lesson, "chapter", None) is not None
            else None
        ),
        story=story_doc,
        resources=resources,
        previous=prev_ref,
        next=next_ref,
        seo=seo,
        alternates=alternates,
        access=access_out(decision, preview_truncated=preview_truncated),
    )


def load_bulk_lessons(
    request,
    response: HttpResponse,
    locale: str,
    course_slug: str,
    *,
    schemas: dict,
    resolvers: dict,
    order_key_fn,
    resolve_published_detail_fn,
    published_list_extras_fn,
):
    """Return every visible lesson of a course in one batched response."""
    if not course_slug:
        return schemas["LessonBulkOut"](count=0, items=[])

    parent_course = resolve_published_detail_fn(Course, "course", locale, course_slug)
    if parent_course is None:
        return schemas["LessonBulkOut"](count=0, items=[])

    try:
        course_dec = check_detail_access(
            request, TargetType.COURSE, parent_course.slug, not_found_message="Course not found"
        )
    except HttpError:
        mark_private_response(request, response, restricted=True)
        return schemas["LessonBulkOut"](count=0, items=[])

    lessons = list(
        Lesson.objects.public()
        .filter(course_id=parent_course.pk, locale=locale)
        .select_related("course", "story", "social_image", "chapter")
        .prefetch_related(Prefetch("story__sections__blocks"))
        .order_by("position", "id")
    )
    for extra in published_list_extras_fn(Lesson, "lesson", locale, {item.pk for item in lessons}):
        if getattr(extra, "course_id", None) != parent_course.pk:
            continue
        lessons.append(extra)
    lessons = sorted(lessons, key=order_key_fn)

    visible, decisions, restricted = filter_items_for_request(
        request,
        TargetType.LESSON,
        lessons,
        lambda item: f"{parent_course.slug}/{item.slug}",
        chapter_key_fn=lambda item: (
            f"{parent_course.slug}/{item.chapter.slug}"
            if getattr(item, "chapter", None) is not None
            else None
        ),
    )

    items = []
    for lesson in visible:
        key = f"{parent_course.slug}/{lesson.slug}"
        dec = decisions[key]
        items.append(
            build_lesson_detail_payload(
                request,
                parent_course,
                lesson,
                visible,
                dec,
                schemas=schemas,
                resolvers=resolvers,
            )
        )

    mark_private_response(
        request,
        response,
        restricted=(
            restricted or course_dec.access_mode != AccessMode.PUBLIC or not course_dec.allowed
        ),
    )
    return schemas["LessonBulkOut"](count=len(items), items=items)
