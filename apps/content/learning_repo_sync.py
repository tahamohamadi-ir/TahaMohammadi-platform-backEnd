"""Courses repo sync: the repo is where lesson text is written; the CMS stays
the publication gate.

The courses repo (``tahamohamadi-ir/tahamohamadi-website-courses``) sends one
course bundle after every merge to ``main``. The bundle goes through the same
check and write as the admin import, with these rules:

- new lessons and chapters are written as drafts, for the owner to review and
  publish in the admin as before;
- lessons that are already published take the new text and are published
  again (fresh snapshot), so a merged fix reaches the site at the next build;
- warnings do not stop a sync (the repo's own check runs first);
- lessons that are no longer in the bundle are left alone and reported.

The course row (and its other-language twin) records where its text lives in
``content_repo``, so the admin can tell editors to change the text there.
"""

from __future__ import annotations

from django.db import transaction
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from apps.content.learning_import import commit_import, course_pair, plan_import, publish_lesson
from apps.content.models import Course, Lesson


class _Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class _Localized(_Fields):
    fa: str = Field(min_length=1, max_length=4000)
    en: str = Field(min_length=1, max_length=4000)


class _Source(_Fields):
    title: str = Field(min_length=1, max_length=300)
    authors: str = Field(default="", max_length=300)
    edition: str = Field(default="", max_length=60)


class _Metadata(_Fields):
    slug: str
    title: _Localized
    description: _Localized
    source: _Source
    level: str

    def fields(self, locale):
        return {
            "title": getattr(self.title, locale),
            "description": getattr(self.description, locale),
            "level": self.level,
            "source_title": self.source.title,
            "source_authors": self.source.authors,
            "source_edition": self.source.edition,
        }


def sync_course(
    slug: str, text: str, source: str = "", dry_run: bool = False, metadata: dict | None = None
) -> tuple[int, dict]:
    """Return ``(http_status, report)``."""
    course = (
        Course.objects.filter(slug=slug, locale="fa").first()
        or Course.objects.filter(slug=slug).order_by("locale").first()
    )
    if course is None:
        return 404, {
            "ok": False,
            "message": f"No course '{slug}'. Create it in the admin first.",
        }
    manifest = None
    if metadata is not None:
        from apps.content.models import CourseLevel

        try:
            manifest = _Metadata.model_validate(metadata)
            if (
                manifest.slug != slug
                or manifest.level not in CourseLevel.values
                or max(len(manifest.title.fa), len(manifest.title.en)) > 200
                or any(
                    chr(0) in value
                    for loc in ("fa", "en")
                    for value in manifest.fields(loc).values()
                )
            ):
                raise ValueError
        except (ValidationError, ValueError):
            return 422, {"ok": False, "message": "invalid course metadata or slug"}
    plan = plan_import(course, text, update_published=True)
    report = plan.report()
    lessons = [
        {
            "slug": item["slug"],
            "action": item["action"],
            "errors": item["errors"],
            "warnings": [w["code"] for w in item["warnings"]],
        }
        for item in report["lessons"]
    ]
    out = {
        "ok": bool(report["ok"]),
        "dryRun": dry_run,
        "course": slug,
        "errors": report["errors"],
        "lessons": lessons,
        "chapters": {
            s: a for (kind, s), a in plan.actions.items() if kind == "chapter" and a != "unchanged"
        },
    }
    if not report["ok"]:
        return 422, out

    courses = [c for c in course_pair(course).values() if c is not None]
    in_bundle = {lesson.slug for lesson in plan.check.lessons}
    out["notInBundle"] = sorted(
        set(Lesson.objects.filter(course__in=courses).values_list("slug", flat=True)) - in_bundle
    )
    changed = [
        s for (kind, s), a in plan.actions.items() if kind == "lesson" and a in ("create", "update")
    ]
    out["newDrafts"] = sorted(
        s for (kind, s), a in plan.actions.items() if kind == "lesson" and a == "create"
    )
    if manifest:
        out["metadata"] = {
            c.locale: sorted(k for k, v in manifest.fields(c.locale).items() if getattr(c, k) != v)
            for c in courses
        }
    if dry_run:
        out["changed"] = sorted(changed)
        return 200, out

    with transaction.atomic():
        out["written"] = commit_import(course, plan)
        courses = [c for c in course_pair(Course.objects.get(pk=course.pk)).values() if c]
        republished = []
        for row in Lesson.objects.select_for_update().filter(
            course__in=courses, slug__in=changed, status="published"
        ):
            publish_lesson(row)
            republished.append(f"{row.locale}/{row.slug}")
        if source:
            Course.objects.filter(pk__in=[c.pk for c in courses]).update(
                content_repo=source.strip()[:300]
            )
        rebuild = bool(republished or out["chapters"])
        if manifest:
            from apps.api.admin_content import _record_publication_snapshot

            for row in Course.objects.select_for_update().filter(pk__in=[c.pk for c in courses]):
                changes = {
                    k: v for k, v in manifest.fields(row.locale).items() if getattr(row, k) != v
                }
                out["metadata"][row.locale] = sorted(changes)
                if changes:
                    for key, value in changes.items():
                        setattr(row, key, value)
                    row.save(update_fields=[*changes, "updated_at"])
                    if row.status == "published":
                        _record_publication_snapshot(row, "course", user=None)
                        rebuild = True
        if rebuild:
            from apps.rebuild.github_dispatch import request_site_build_on_commit

            request_site_build_on_commit(f"courses repo sync: {slug}")
    out["republished"] = sorted(republished)
    out["rebuildRequested"] = rebuild
    return 200, out
