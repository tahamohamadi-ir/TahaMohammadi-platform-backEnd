"""Export a course chapter from the database as an LMD Bundle v2 (Learning v2 B1-09).

Usage: python manage.py export_learning_bundle --course <slug> [--chapter ch1 ...]
The English bodies are written complete (repeated neutral fields are allowed).
Export -> import into an empty database -> export gives the same text.
"""

from __future__ import annotations

import sys

import yaml
from django.core.management.base import BaseCommand, CommandError

from apps.content.learning_import import _lesson_body, course_pair
from apps.content.models import Course, LessonKind

LOCALES = ("fa", "en")


def _header(kind: str, data: dict) -> str:
    data = {k: v for k, v in data.items() if v not in (None, "", [])}
    text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=4096) if data else ""
    return f"@@@ {kind}\n{text}@@@\n"


def export_bundle(course: Course, chapters: list[str] | None = None) -> str:
    pair = course_pair(course)
    locales = [loc for loc in LOCALES if pair.get(loc) is not None]
    base = pair["fa"] or course
    out = [_header("bundle", {"version": 2, "course": base.slug, "locales": None})]
    if locales != list(LOCALES):
        out[0] = _header("bundle", {"version": 2, "course": base.slug, "locales": locales})
    rows = base.chapters.order_by("position", "slug")
    if chapters:
        rows = rows.filter(slug__in=chapters)
    for ch in rows:
        out.append(
            _header(
                "chapter", {"slug": ch.slug, "position": ch.position, "source_ref": ch.source_ref}
            )
        )
        for loc in locales:
            twin = pair[loc].chapters.filter(slug=ch.slug).first()
            out.append(
                _header(
                    loc,
                    {
                        "title": twin.title if twin else ch.title,
                        "summary": twin.summary if twin else "",
                    },
                )
            )
        for lesson in base.lessons.filter(chapter=ch).order_by("position", "slug"):
            out.append(
                _header(
                    "lesson",
                    {
                        "slug": lesson.slug,
                        "chapter": ch.slug,
                        "kind": None
                        if lesson.lesson_kind == LessonKind.LESSON
                        else lesson.lesson_kind,
                        "minutes": lesson.minutes,
                        "source_ref": lesson.source_ref,
                        "concepts": list(lesson.concepts or []),
                        "requires": sorted(lesson.requires.values_list("slug", flat=True)),
                    },
                )
            )
            for loc in locales:
                row = pair[loc].lessons.filter(slug=lesson.slug).first()
                if row is None:
                    raise CommandError(f"lesson '{lesson.slug}' has no '{loc}' version")
                out.append(
                    _header(
                        loc,
                        {
                            "title": row.title,
                            "summary": row.summary,
                            "objectives": row.objective_list(),
                        },
                    )
                )
                body = (_lesson_body(row) or "").rstrip("\n")
                out.append(body + "\n" if body else "")
    if not chapters:
        terms = _glossary(pair, locales)
        if terms:
            out.append(_header("glossary", {"terms": terms}))
    return "".join(out)


def _glossary(pair: dict, locales: list[str]) -> list[dict]:
    """The course glossary as bundle terms, merged across the locale courses by slug."""
    terms: dict[str, dict] = {}
    for loc in locales:
        for row in pair[loc].glossary.order_by("slug"):
            term = terms.setdefault(row.slug, {"slug": row.slug})
            term[loc] = row.term
            if row.definition:
                term[f"def_{loc}"] = row.definition
    return [terms[k] for k in sorted(terms)]


class Command(BaseCommand):
    help = "Print a course's chapters and lessons as an LMD Bundle v2."

    def add_arguments(self, parser):
        parser.add_argument("--course", required=True, help="course slug")
        parser.add_argument("--chapter", action="append", help="chapter slug (repeatable)")

    def handle(self, *args, **options):
        course = (
            Course.objects.filter(slug=options["course"], locale="fa").first()
            or Course.objects.filter(slug=options["course"]).first()
        )
        if course is None:
            raise CommandError(f"no course '{options['course']}'")
        sys.stdout.buffer.write(export_bundle(course, options["chapter"]).encode("utf-8"))
