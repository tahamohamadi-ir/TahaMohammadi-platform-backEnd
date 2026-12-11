"""Admin roadmaps router (ROADMAP-V1).

Roadmap text is written in the courses repo and synced; the admin only lists,
previews and publishes. Endpoints (under ``/api/v1/admin/learning/roadmaps``):

- GET  /                 -> every roadmap with status, version and warning count
- GET  /{slug}           -> document, link report and a resolved preview per locale
- POST /{slug}/publish   -> publish and request a site build
- POST /{slug}/unpublish -> back to draft and request a site build
"""

from __future__ import annotations

from ninja import Router, Schema

from apps.api.admin_common import NOT_FOUND, AdminError, _check_csrf, _require_admin_otp
from apps.content.models import Roadmap
from apps.content.roadmaps import admin_preview, set_published

roadmap_router = Router(tags=["learning"])


class RoadmapAdminOut(Schema):
    slug: str
    kind: str
    domain: str
    status: str
    version: int
    locales: list[str]
    titleFa: str
    titleEn: str
    nodeCount: int
    warningCount: int
    source: str
    syncedAt: str | None
    publishedAt: str | None


class RoadmapAdminDetailOut(RoadmapAdminOut):
    document: dict
    linkReport: list[dict]
    preview: dict


def _out(row: Roadmap) -> dict:
    return {
        "slug": row.slug,
        "kind": row.kind,
        "domain": row.domain,
        "status": row.status,
        "version": row.version,
        "locales": list(row.locales or []),
        "titleFa": row.text("fa").get("title", ""),
        "titleEn": row.text("en").get("title", ""),
        "nodeCount": sum(len(s["nodes"]) for s in row.document.get("stages", [])),
        "warningCount": len(row.link_report or []),
        "source": row.source,
        "syncedAt": row.synced_at.isoformat() if row.synced_at else None,
        "publishedAt": row.published_at.isoformat() if row.published_at else None,
    }


def _row(slug: str) -> Roadmap:
    row = Roadmap.objects.filter(slug=slug).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "Roadmap not found.")
    return row


@roadmap_router.get("", response=list[RoadmapAdminOut])
def list_roadmaps(request):
    _require_admin_otp(request)
    return [_out(r) for r in Roadmap.objects.order_by("position", "slug")]


@roadmap_router.get("/{slug}", response=RoadmapAdminDetailOut)
def get_roadmap(request, slug: str):
    _require_admin_otp(request)
    row = _row(slug)
    return {
        **_out(row),
        "document": row.document,
        "linkReport": list(row.link_report or []),
        "preview": admin_preview(row),
    }


@roadmap_router.post("/{slug}/publish", response=RoadmapAdminOut)
def publish_roadmap(request, slug: str):
    _require_admin_otp(request)
    _check_csrf(request)
    return _out(set_published(_row(slug), True))


@roadmap_router.post("/{slug}/unpublish", response=RoadmapAdminOut)
def unpublish_roadmap(request, slug: str):
    _require_admin_otp(request)
    _check_csrf(request)
    return _out(set_published(_row(slug), False))
