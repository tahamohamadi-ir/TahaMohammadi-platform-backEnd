"""Learning roadmaps (ROADMAP-V1): sync from the courses repo, public projection.

- ``sync_roadmap`` takes one YAML file from the courses repo's workflow. A new
  roadmap is written as a draft for the owner to publish in the admin; a
  published one takes the new document and stays published (site rebuild).
- ``public_list`` / ``public_detail`` resolve every link against what is
  published in the requested locale *now*: a link to an unpublished or missing
  course, chapter or lesson has ``href: null`` and the node says so.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from apps.content.models import Course, Lesson, LifecycleStatus, Roadmap
from apps.content.roadmap_doc import check_links, iter_links, parse

LOCALES = ("fa", "en")


def _titleize(ref: str) -> str:
    return ref.rsplit("/", 1)[-1].replace("-", " ").strip().capitalize()


def _exists_lookup():
    """lookup(kind, ref) for the sync: does the target exist in any locale/status?"""
    courses = set(Course.objects.values_list("slug", flat=True))
    lessons = {f"{c}/{s}" for c, s in Lesson.objects.values_list("course__slug", "slug").distinct()}
    chapters = {
        f"{c}/{s}"
        for c, s in Course.objects.filter(chapters__isnull=False)
        .values_list("slug", "chapters__slug")
        .distinct()
    }
    roadmaps = set(Roadmap.objects.values_list("slug", flat=True))

    def lookup(kind: str, ref: str) -> str:
        pool = {"course": courses, "lesson": lessons, "chapter": chapters, "roadmap": roadmaps}[
            kind
        ]
        return "ok" if ref in pool else "unknown"

    return lookup


def sync_roadmap(slug: str, text: str, source: str = "", dry_run: bool = False) -> tuple[int, dict]:
    """Return ``(http_status, report)``."""
    doc, errors, warnings = parse(text, slug)
    out: dict = {
        "ok": False,
        "dryRun": dry_run,
        "slug": slug,
        "errors": errors,
        "warnings": warnings,
    }
    if doc is None:
        return 422, out
    link_warnings = check_links(doc, _exists_lookup())
    # A roadmap may link to itself only through another roadmap that is not here yet.
    warnings = warnings + link_warnings
    out["warnings"] = warnings
    out["ok"] = True

    row = Roadmap.objects.filter(slug=slug).first()
    if row is None:
        action = "create"
    elif row.document == doc and row.source == (source or row.source):
        action = "unchanged"
    else:
        action = "update"
    out["action"] = action
    out["version"] = (row.version if row else 0) + (1 if action != "unchanged" else 0)
    if dry_run or action == "unchanged":
        if row is not None and not dry_run:
            Roadmap.objects.filter(pk=row.pk).update(
                synced_at=timezone.now(), link_report=link_warnings
            )
        out["published"] = bool(row and row.status == LifecycleStatus.PUBLISHED)
        out["rebuildRequested"] = False
        return 200, out

    with transaction.atomic():
        row = Roadmap.objects.select_for_update().filter(slug=slug).first() or Roadmap(slug=slug)
        if row.pk:
            row.version += 1
        row.kind = doc["kind"]
        row.domain = doc["domain"]
        row.position = doc["position"]
        row.locales = doc["locales"]
        row.document = doc
        row.source = (source or row.source or "").strip()[:300]
        row.synced_at = timezone.now()
        row.link_report = link_warnings
        row.save()
        published = row.status == LifecycleStatus.PUBLISHED
        if published:
            from apps.rebuild.github_dispatch import request_site_build_on_commit

            request_site_build_on_commit(f"courses repo sync: roadmap {slug}")
    out["version"] = row.version
    out["published"] = published
    out["rebuildRequested"] = published
    return 200, out


def set_published(row: Roadmap, published: bool) -> Roadmap:
    """Publish or unpublish a roadmap and ask for a site build."""
    from apps.rebuild.github_dispatch import request_site_build_on_commit

    with transaction.atomic():
        if published:
            row.status = LifecycleStatus.PUBLISHED
            row.published_at = row.published_at or timezone.now()
            if row.published_at > timezone.now():
                row.published_at = timezone.now()
        else:
            row.status = LifecycleStatus.DRAFT
        row.save(update_fields=["status", "published_at", "updated_at"])
        request_site_build_on_commit(
            f"roadmap {'published' if published else 'unpublished'}: {row.slug}"
        )
    return row


class Resolver:
    """Resolve links of several roadmaps for one locale with a fixed number of queries."""

    def __init__(self, locale: str, docs: list[dict], published_only: bool = True):
        self.locale = locale
        roadmap_slugs = {
            link["ref"]
            for doc in docs
            for _, _, link in iter_links(doc)
            if link["kind"] == "roadmap"
        }
        rm = Roadmap.objects.filter(slug__in=roadmap_slugs)
        if published_only:
            rm = rm.public()
        self.roadmaps = {r.slug: r for r in rm if locale in (r.locales or [])}
        course_slugs = {
            link["ref"].split("/", 1)[0]
            for doc in [*docs, *(r.document for r in self.roadmaps.values())]
            for _, _, link in iter_links(doc)
            if link["kind"] != "roadmap"
        }
        courses = Course.objects.filter(locale=locale, slug__in=course_slugs)
        lessons = Lesson.objects.filter(locale=locale, course__slug__in=course_slugs)
        if published_only:
            courses = courses.public()
            lessons = lessons.public()
        self.courses = {c.slug: c.title for c in courses}
        self.lessons: dict[str, tuple[str, str]] = {}  # "course/lesson" -> (title, chapter slug)
        self.by_course: dict[str, list[str]] = {}
        self.by_chapter: dict[str, list[str]] = {}
        self.chapter_titles: dict[str, str] = {}
        for lesson in lessons.select_related("course", "chapter").order_by(
            "course__slug", "chapter__position", "position", "slug"
        ):
            if lesson.course.slug not in self.courses:
                continue
            key = f"{lesson.course.slug}/{lesson.slug}"
            chapter = lesson.chapter.slug if lesson.chapter else ""
            self.lessons[key] = (lesson.title, chapter)
            self.by_course.setdefault(lesson.course.slug, []).append(key)
            if chapter:
                ck = f"{lesson.course.slug}/{chapter}"
                self.by_chapter.setdefault(ck, []).append(key)
                self.chapter_titles[ck] = lesson.chapter.title
        self._roadmap_keys: dict[str, list[str]] = {}

    def roadmap_keys(self, slug: str) -> list[str]:
        """Lesson keys of the core nodes of another roadmap (one level only)."""
        if slug not in self._roadmap_keys:
            keys: list[str] = []
            row = self.roadmaps.get(slug)
            if row is not None:
                for stage in row.document.get("stages", []):
                    for node in stage["nodes"]:
                        if node["importance"] != "core":
                            continue
                        for link in node["links"]:
                            keys.extend(self._keys(link))
            self._roadmap_keys[slug] = list(dict.fromkeys(keys))
        return self._roadmap_keys[slug]

    def _keys(self, link: dict) -> list[str]:
        kind, ref = link["kind"], link["ref"]
        if kind == "lesson":
            return [ref] if ref in self.lessons else []
        if kind == "chapter":
            return list(self.by_chapter.get(ref, []))
        if kind == "course":
            return list(self.by_course.get(ref, []))
        return []

    def link(self, link: dict) -> dict:
        kind, ref = link["kind"], link["ref"]
        loc = self.locale
        title, href, published = _titleize(ref), None, False
        if kind == "course" and ref in self.courses:
            title, href, published = self.courses[ref], f"/{loc}/education/{ref}/", True
        elif kind == "chapter" and ref in self.by_chapter:
            course, chapter = ref.split("/", 1)
            title = self.chapter_titles[ref]
            href, published = f"/{loc}/education/{course}/#ch-{chapter}", True
        elif kind == "lesson" and ref in self.lessons:
            course, lesson = ref.split("/", 1)
            title = self.lessons[ref][0]
            href, published = f"/{loc}/education/{course}/lessons/{lesson}/", True
        elif kind == "roadmap" and ref in self.roadmaps:
            title = self.roadmaps[ref].text(loc).get("title", _titleize(ref))
            href, published = f"/{loc}/roadmaps/{ref}/", True
        keys = self.roadmap_keys(ref) if kind == "roadmap" and published else self._keys(link)
        return {
            "kind": kind,
            "ref": ref,
            "title": title,
            "href": href,
            "published": published,
            "lessonKeys": keys,
        }


def _content_state(links: list[dict], resources: list[dict]) -> str:
    if links:
        live = sum(1 for link in links if link["published"])
        if live == len(links):
            return "on-site"
        if live:
            return "partial"
    if resources:
        return "external"
    return "none"


def project(row: Roadmap, locale: str, resolver: Resolver) -> dict:
    doc = row.document
    text = row.text(locale)
    stages = []
    node_count = on_site = 0
    for stage in doc.get("stages", []):
        nodes = []
        for node in stage["nodes"]:
            links = [resolver.link(link) for link in node["links"]]
            state = _content_state(links, node["resources"])
            node_count += 1
            on_site += state in ("on-site", "partial")
            ntext = node.get(locale) or {}
            nodes.append(
                {
                    "id": node["id"],
                    "importance": node["importance"],
                    "choice": node["choice"],
                    "label": ntext.get("label", node["id"]),
                    "summary": ntext.get("summary", ""),
                    "requires": node["requires"],
                    "contentState": state,
                    "links": links,
                    "resources": node["resources"],
                }
            )
        stages.append(
            {
                "id": stage["id"],
                "title": (stage.get(locale) or {}).get("title", stage["id"]),
                "nodes": nodes,
            }
        )
    other = "en" if locale == "fa" else "fa"
    return {
        "slug": row.slug,
        "kind": row.kind,
        "domain": row.domain,
        "position": row.position,
        "version": row.version,
        "title": text.get("title", row.slug),
        "summary": text.get("summary", ""),
        "audience": text.get("audience", ""),
        "alternateAvailable": other in (row.locales or []),
        "reference": doc.get("reference", []),
        "stageCount": len(stages),
        "nodeCount": node_count,
        "onSiteCount": on_site,
        "updatedAt": row.updated_at.isoformat() if row.updated_at else None,
        "stages": stages,
    }


def public_rows(locale: str):
    return [
        r
        for r in Roadmap.objects.public().order_by("position", "slug")
        if locale in (r.locales or [])
    ]


def public_list(locale: str) -> list[dict]:
    rows = public_rows(locale)
    resolver = Resolver(locale, [r.document for r in rows])
    items = []
    for row in rows:
        full = project(row, locale, resolver)
        full.pop("stages")
        full.pop("reference")
        items.append(full)
    return items


def public_detail(locale: str, slug: str) -> dict | None:
    row = Roadmap.objects.public().filter(slug=slug).first()
    if row is None or locale not in (row.locales or []):
        return None
    return project(row, locale, Resolver(locale, [row.document]))


def admin_preview(row: Roadmap) -> dict:
    """Both locales, resolved against published content, whatever the roadmap's own status."""
    out = {}
    for locale in row.locales or []:
        out[locale] = project(row, locale, Resolver(locale, [row.document], published_only=True))
    return out
