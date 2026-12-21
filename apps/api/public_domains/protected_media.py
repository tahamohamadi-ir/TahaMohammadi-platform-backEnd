"""Protected media download handler with optional Nginx ``X-Accel-Redirect`` (Wave 2A)."""

from __future__ import annotations

from pathlib import PurePosixPath

from django.conf import settings
from django.http import FileResponse, HttpResponse
from ninja.errors import HttpError

from apps.access.content_filter import request_actor
from apps.access.evaluator import evaluate_access
from apps.access.models import DeniedVisibility, TargetType
from apps.content.models import Article, Book, Course, Lesson
from apps.media.models import Media


def _owner_targets_for_media(media: Media) -> list[tuple[str, str, str | None]]:
    """Collect ``(target_type, target_key, chapter_key)`` owners referencing ``media``."""
    targets: list[tuple[str, str, str | None]] = []

    for book in Book.objects.filter(cover_media=media).only("slug"):
        targets.append((TargetType.BOOK, book.slug, None))
    for art in Article.objects.filter(featured_image=media).only("slug"):
        targets.append((TargetType.ARTICLE, art.slug, None))
    for course in Course.objects.filter(cover_media=media).only("slug"):
        targets.append((TargetType.COURSE, course.slug, None))
    for lesson in (
        Lesson.objects.filter(social_image=media)
        .select_related("course", "chapter")
        .only("slug", "course__slug", "chapter__slug")
    ):
        ch_key = f"{lesson.course.slug}/{lesson.chapter.slug}" if lesson.chapter_id else None
        targets.append((TargetType.LESSON, f"{lesson.course.slug}/{lesson.slug}", ch_key))
    return targets


def serve_protected_media(request, media_id: int) -> HttpResponse:
    """Serve an active media file after verifying ADR-0014 access rules on its owners."""
    media = Media.objects.filter(pk=media_id, is_active=True).first()
    if media is None or not media.file:
        raise HttpError(404, "media not found")

    account, user = request_actor(request)
    for t_type, t_key, ch_key in _owner_targets_for_media(media):
        dec = evaluate_access(account, t_type, t_key, user=user, chapter_key=ch_key)
        if not dec.allowed:
            if dec.denied_visibility == DeniedVisibility.HIDE:
                raise HttpError(404, "media not found")
            raise HttpError(403, "access denied")

    filename = PurePosixPath(media.file.name).name or f"media-{media.pk}"
    content_type = media.mime or "application/octet-stream"
    accel_prefix = str(getattr(settings, "PROTECTED_MEDIA_ACCEL_PREFIX", "") or "").rstrip("/")
    if accel_prefix:
        resp = HttpResponse(content_type=content_type)
        resp["X-Accel-Redirect"] = f"{accel_prefix}/{media.file.name.lstrip('/')}"
        resp["Content-Disposition"] = f'inline; filename="{filename}"'
    else:
        resp = FileResponse(
            media.file.open("rb"),
            as_attachment=False,
            filename=filename,
            content_type=content_type,
        )

    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "private, no-store"
    resp["Vary"] = "Cookie"
    resp["X-Robots-Tag"] = "noindex, nofollow"
    return resp
