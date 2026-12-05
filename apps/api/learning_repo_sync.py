"""``POST /api/learning/bundle-sync`` for the courses repo's workflow.

Machine endpoint, not part of the public or admin API: a bearer token
(``LEARNING_SYNC_TOKEN``) and nothing else. The body is the course bundle as
UTF-8 text; ``course`` (slug), ``source`` (repo/path, stored on the course)
and ``dryRun=1`` come in the query string. See ``apps.content.learning_repo_sync``.
"""

from __future__ import annotations

import hmac

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.content.learning_repo_sync import sync_course

MAX_BYTES = 8 * 1024 * 1024


def _reply(status: int, data: dict) -> JsonResponse:
    resp = JsonResponse(data, status=status, json_dumps_params={"ensure_ascii": False})
    resp["Cache-Control"] = "no-store"
    return resp


@csrf_exempt
@require_http_methods(["POST"])
def learning_bundle_sync(request):
    token = getattr(settings, "LEARNING_SYNC_TOKEN", "") or ""
    given = request.headers.get("Authorization", "")
    if (
        len(token) < 32
        or not given.startswith("Bearer ")
        or not hmac.compare_digest(given[7:].encode(), token.encode())
    ):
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
    status, data = sync_course(
        slug,
        text,
        source=request.GET.get("source", ""),
        dry_run=request.GET.get("dryRun") in ("1", "true"),
    )
    return _reply(status, data)
