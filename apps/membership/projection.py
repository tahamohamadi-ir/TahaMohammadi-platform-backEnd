"""Derive admin-facing learning rows from the reader's progress document.

ADR-0012 decision 4: ``MemberProgress.data`` is the only write path for
progress. ``Enrollment`` and ``LessonCompletion`` are a read model projected
from that document, so every number the admin sees can be recomputed from the
document alone (``manage.py rebuild_member_projections``).

Document shape (``LxStore``, ``Front-End/public-site/src/learning/progress.ts``):

    {"v": 2,
     "lessons": {"<course-slug>/<lesson-slug>": {"seen": [...], "done": bool,
                                                 "quiz": {"<id>": {"ok": bool,
                                                                   "tries": int,
                                                                   "at": ms}}}},
     "exams": {"<course-slug>/<chapter-slug>": [...]},
     "game": {"xp": int, ...}}

The lesson key carries no locale, because one browser reads one locale at a
time. Resolution therefore prefers the account's own locale and falls back to
any locale that has such a course and lesson; a key that matches nothing is
skipped rather than guessed.
"""

from __future__ import annotations

import datetime

from django.db import transaction
from django.utils import timezone

from apps.content.models import Course, Lesson, LifecycleStatus
from apps.membership.models import (
    Account,
    AccountState,
    Enrollment,
    EnrollmentSource,
    EnrollmentState,
    LessonCompletion,
    MemberProgress,
)


def _as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _ms_to_dt(value: object) -> datetime.datetime | None:
    """Milliseconds since the epoch (the browser's ``Date.now()``) to UTC."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    try:
        return datetime.datetime.fromtimestamp(number / 1000, tz=datetime.UTC)
    except (OverflowError, OSError, ValueError):
        return None


def parse_lesson_keys(data: dict) -> dict[tuple[str, str], dict]:
    """``{(course_slug, lesson_slug): lesson_entry}`` for well-formed keys."""
    out: dict[tuple[str, str], dict] = {}
    for key, entry in _as_dict(data.get("lessons")).items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        course_slug, _, lesson_slug = key.partition("/")
        if not course_slug or not lesson_slug:
            continue
        out[(course_slug, lesson_slug)] = entry
    return out


def _resolve_lessons(
    keys: set[tuple[str, str]], preferred_locale: str
) -> dict[tuple[str, str], Lesson]:
    """Map document keys to published lessons, preferring one locale.

    One query per locale group rather than per key: fetch every candidate by
    slug pair, then pick the preferred locale when both exist.
    """
    if not keys:
        return {}
    course_slugs = {course for course, _ in keys}
    lesson_slugs = {lesson for _, lesson in keys}
    candidates = (
        Lesson.objects.filter(
            course__slug__in=course_slugs,
            slug__in=lesson_slugs,
            status=LifecycleStatus.PUBLISHED,
        )
        .select_related("course")
        .only("id", "slug", "locale", "course__id", "course__slug", "course__locale")
    )
    resolved: dict[tuple[str, str], Lesson] = {}
    for lesson in candidates:
        key = (lesson.course.slug, lesson.slug)
        if key not in keys:
            continue
        current = resolved.get(key)
        if current is None or (
            current.locale != preferred_locale and lesson.locale == preferred_locale
        ):
            resolved[key] = lesson
    return resolved


def _published_lesson_totals(course_ids: set[int]) -> dict[int, int]:
    if not course_ids:
        return {}
    rows = (
        Lesson.objects.filter(course_id__in=course_ids, status=LifecycleStatus.PUBLISHED)
        .values_list("course_id")
        .order_by()
    )
    totals: dict[int, int] = dict.fromkeys(course_ids, 0)
    for (course_id,) in rows:
        totals[course_id] = totals.get(course_id, 0) + 1
    return totals


def _quiz_counts(entry: dict) -> tuple[int, int, datetime.datetime | None]:
    """Correct answers, questions attempted, and the latest answer time."""
    quiz = _as_dict(entry.get("quiz"))
    correct = 0
    latest: datetime.datetime | None = None
    for item in quiz.values():
        if not isinstance(item, dict):
            continue
        if item.get("ok") is True:
            correct += 1
        at = _ms_to_dt(item.get("at"))
        if at and (latest is None or at > latest):
            latest = at
    return correct, len(quiz), latest


@transaction.atomic
def project_account(account: Account) -> dict[str, int]:
    """Rebuild this account's projection rows from its progress document.

    Idempotent: running it twice on one document leaves the same rows. Returns
    counts for the caller's log or test assertion.
    """
    # Read the document from the database, not from the instance's cached
    # relation: a caller that just created or wrote the row holds a stale copy,
    # and projecting that would quietly erase the rows it should have produced.
    stored = MemberProgress.objects.filter(account=account).values_list("data", flat=True).first()
    document = _as_dict(stored)
    entries = parse_lesson_keys(document)
    resolved = _resolve_lessons(set(entries), account.locale)

    completions: list[LessonCompletion] = []
    touched_courses: dict[int, Course] = {}
    per_course_done: dict[int, int] = {}
    per_course_latest: dict[int, datetime.datetime | None] = {}

    for key, entry in entries.items():
        lesson = resolved.get(key)
        if lesson is None:
            continue
        course = lesson.course
        touched_courses[course.id] = course
        correct, total, latest = _quiz_counts(entry)
        if latest and (
            per_course_latest.get(course.id) is None or latest > per_course_latest[course.id]
        ):
            per_course_latest[course.id] = latest
        if entry.get("done") is not True:
            continue
        per_course_done[course.id] = per_course_done.get(course.id, 0) + 1
        completions.append(
            LessonCompletion(
                account=account,
                lesson=lesson,
                course=course,
                done_at=latest,
                quiz_correct=correct,
                quiz_total=total,
            )
        )

    # Completions are a pure function of the document: replace, never merge.
    LessonCompletion.objects.filter(account=account).delete()
    LessonCompletion.objects.bulk_create(completions)

    totals = _published_lesson_totals(set(touched_courses))
    existing = {e.course_id: e for e in Enrollment.objects.filter(account=account)}
    now = timezone.now()
    newly_completed_courses: list[Course] = []

    for course_id, course in touched_courses.items():
        total = totals.get(course_id, 0)
        done = per_course_done.get(course_id, 0)
        completed = bool(total) and done >= total
        row = existing.get(course_id)
        if row is None:
            Enrollment.objects.create(
                account=account,
                course=course,
                source=EnrollmentSource.PROGRESS,
                state=EnrollmentState.COMPLETED if completed else EnrollmentState.ACTIVE,
                lessons_done=done,
                lessons_total=total,
                last_activity_at=per_course_latest.get(course_id),
                completed_at=now if completed else None,
            )
            if completed:
                newly_completed_courses.append(course)
            continue
        was_completed = row.completed_at is not None
        row.lessons_done = done
        row.lessons_total = total
        row.last_activity_at = per_course_latest.get(course_id) or row.last_activity_at
        if completed:
            # An archived enrollment stays archived: only the member unarchives it.
            if row.state != EnrollmentState.ARCHIVED:
                row.state = EnrollmentState.COMPLETED
            row.completed_at = row.completed_at or now
            if not was_completed:
                newly_completed_courses.append(course)
        elif row.state == EnrollmentState.COMPLETED:
            row.state = EnrollmentState.ACTIVE
            row.completed_at = None
        row.save(
            update_fields=[
                "lessons_done",
                "lessons_total",
                "last_activity_at",
                "state",
                "completed_at",
            ]
        )

    # Enrollments the member asked for but has no progress in keep their row and
    # only have their totals refreshed, so an explicit enroll is never erased.
    untouched = [e for cid, e in existing.items() if cid not in touched_courses]
    if untouched:
        refreshed = _published_lesson_totals({e.course_id for e in untouched})
        for row in untouched:
            total = refreshed.get(row.course_id, 0)
            if row.lessons_total != total or row.lessons_done:
                row.lessons_total = total
                row.lessons_done = 0
                row.save(update_fields=["lessons_total", "lessons_done"])

    # Server-verified gamification points (ADR-0013): only minted for active
    # accounts upon verified lesson/course completion, keyed idempotently so
    # replay/rebuild never double-awards points and client XP is never trusted.
    if account.state == AccountState.ACTIVE and (completions or newly_completed_courses):
        from apps.growth.models import PointEventType
        from apps.growth.services import award_points_for_event

        for comp in completions:
            award_points_for_event(
                account,
                event_type=PointEventType.LESSON_COMPLETED,
                idempotency_key=f"pt:lesson:{account.pk}:{comp.lesson_id}",
                reference_type="lesson",
                reference_id=str(comp.lesson_id),
                note=f"Completed lesson {comp.lesson.slug}",
            )
        for course in newly_completed_courses:
            award_points_for_event(
                account,
                event_type=PointEventType.COURSE_COMPLETED,
                idempotency_key=f"pt:course:{account.pk}:{course.pk}",
                reference_type="course",
                reference_id=str(course.pk),
                note=f"Completed course {course.slug}",
            )

    return {
        "completions": len(completions),
        "enrollments": Enrollment.objects.filter(account=account).count(),
    }
