"""``POST /api/learning/bundle-sync`` for the courses repo's workflow.

Machine endpoint, not part of the public or admin API: a bearer token
(``LEARNING_SYNC_TOKEN``) and nothing else. The body is the course bundle as
UTF-8 text; ``course`` (slug), ``source`` (repo/path, stored on the course)
and ``dryRun=1`` come in the query string. See ``apps.content.learning_repo_sync``.
"""

from __future__ import annotations

import hmac
import json

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.content.learning_repo_sync import sync_course
from apps.content.roadmaps import sync_roadmap

MAX_BYTES = 8 * 1024 * 1024


def _reply(status: int, data: dict) -> JsonResponse:
    resp = JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})
    resp["Cache-Control"] = "no-store"
    return resp


def _authorized(request) -> bool:
    token = getattr(settings, "LEARNING_SYNC_TOKEN", "") or ""
    given = request.headers.get("Authorization", "")
    return (
        len(token) >= 32
        and given.startswith("Bearer ")
        and hmac.compare_digest(given[7:].encode(), token.encode())
    )


@csrf_exempt
@require_http_methods(["POST"])
def learning_bundle_sync(request):
    if not _authorized(request):
        return _reply(403, {"ok": False, "message": "denied"})
    slug = (request.GET.get("course") or "").strip()
    if not slug:
        return _reply(400, {"ok": False, "message": "course is required"})
    # Read the stream ourselves: request.body caps at DATA_UPLOAD_MAX_MEMORY_SIZE.
    raw = request.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        return _reply(413, {"ok": False, "message": "bundle is larger than 8 MB"})
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _reply(400, {"ok": False, "message": "bundle must be UTF-8"})
    metadata = None
    if request.content_type == "application/json":
        try:
            envelope = json.loads(text)
        except (ValueError, RecursionError):
            return _reply(400, {"ok": False, "message": "invalid JSON"})
        if (
            not isinstance(envelope, dict)
            or not isinstance(envelope.get("bundle"), str)
            or not isinstance(envelope.get("metadata"), dict)
        ):
            return _reply(422, {"ok": False, "message": "expected bundle and metadata"})
        text, metadata = envelope["bundle"], envelope["metadata"]
    status, data = sync_course(
        slug,
        text,
        metadata=metadata,
        source=request.GET.get("source", ""),
        dry_run=request.GET.get("dryRun") in ("1", "true"),
    )
    return _reply(status, data)


ROADMAP_MAX_BYTES = 512 * 1024


@csrf_exempt
@require_http_methods(["POST"])
def learning_roadmap_sync(request):
    """``POST /api/learning/roadmap-sync?slug=..&source=..&dryRun=1`` (ROADMAP-V1).

    Body: one ``roadmaps/<slug>.yaml`` file as UTF-8 text. Same bearer token as
    the bundle sync. See ``apps.content.roadmaps.sync_roadmap``.
    """
    if not _authorized(request):
        return _reply(403, {"ok": False, "message": "denied"})
    slug = (request.GET.get("slug") or "").strip()
    if not slug:
        return _reply(400, {"ok": False, "message": "slug is required"})
    raw = request.read(ROADMAP_MAX_BYTES + 1)
    if len(raw) > ROADMAP_MAX_BYTES:
        return _reply(413, {"ok": False, "message": "roadmap is larger than 512 KB"})
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return _reply(400, {"ok": False, "message": "roadmap must be UTF-8"})
    status, data = sync_roadmap(
        slug,
        text,
        source=request.GET.get("source", ""),
        dry_run=request.GET.get("dryRun") in ("1", "true"),
    )
    return _reply(status, data)
