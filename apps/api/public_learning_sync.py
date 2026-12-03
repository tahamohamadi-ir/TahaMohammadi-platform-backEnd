"""Anonymous learning progress sync (Learning v2 P6-06, owner approved 2026-12-03).

A reader's progress lives in their browser. To carry it to another device,
the site can store a copy here behind a random 12-character code:

- ``POST   /api/learning/sync``         store progress, get a new code
- ``GET    /api/learning/sync/{code}``  read it back
- ``PUT    /api/learning/sync/{code}``  replace it; ``rev`` must match the
  stored revision, otherwise 409 returns the stored copy to merge first
- ``DELETE /api/learning/sync/{code}``  forget it

The code is the only key, so anyone holding it can read and change that
progress, and nothing else. Privacy and abuse limits: no IP or other
identifier is stored (the per-IP rate limit lives only in the cache);
bodies over 64 KB are refused; foreign origins are refused; codes unused for
180 days are deleted on the next create and by ``prune_learning_sync``.
"""

from __future__ import annotations

import datetime
import re
import secrets

from django.core.cache import cache
from django.db import IntegrityError
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.utils import timezone
from ninja import Router, Schema

from apps.content.models import LearningSync

sync_router = Router()

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no 0/O, 1/I/L
CODE_LENGTH = 12
MAX_BODY_BYTES = 64 * 1024
SYNC_RETENTION_DAYS = 180
TOUCH_AFTER = datetime.timedelta(hours=12)
RATE_LIMIT_HITS = 120
RATE_LIMIT_WINDOW = 600
CREATE_LIMIT_HITS = 10
CREATE_LIMIT_WINDOW = 3600

_CODE_RE = re.compile(f"^[{ALPHABET}]{{{CODE_LENGTH}}}$")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class SyncIn(Schema):
    data: dict
    rev: int | None = None


class SyncOut(Schema):
    code: str
    rev: int
    data: dict | None = None


class SyncError(Schema):
    error: str
    detail: str = ""


def _json(payload: dict, status: int = 200) -> JsonResponse:
    response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _error(status: int, error: str, detail: str = "") -> JsonResponse:
    return _json({"error": error, "detail": detail}, status)


def normalize_code(raw: str) -> str | None:
    """Accept lower case, spaces, dashes and Persian digits; None if invalid."""
    code = re.sub(r"[\s\-]", "", (raw or "").translate(_DIGITS)).upper()
    return code if _CODE_RE.match(code) else None


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def prune(now: datetime.datetime | None = None) -> int:
    cutoff = (now or timezone.now()) - datetime.timedelta(days=SYNC_RETENTION_DAYS)
    deleted, _ = LearningSync.objects.filter(used_at__lt=cutoff).delete()
    return deleted


def _client_ip(request: HttpRequest) -> str:
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "unknown")


def _same_origin(request: HttpRequest) -> bool:
    host = request.get_host()
    for header in ("HTTP_ORIGIN", "HTTP_REFERER"):
        value = request.META.get(header, "")
        if value and value.split("://", 1)[-1].split("/", 1)[0] != host:
            return False
    return True


def _hit(key: str, limit: int, window: int) -> bool:
    """Count one request; False once ``limit`` is reached in the window."""
    try:
        if cache.add(key, 1, timeout=window):
            return True
        return cache.incr(key) <= limit
    except Exception:
        return True  # a cache outage must not break the reader's page


def _guard(request: HttpRequest, *, create: bool = False) -> JsonResponse | None:
    if len(request.body or b"") > MAX_BODY_BYTES:
        return _error(413, "PAYLOAD_TOO_LARGE", f"at most {MAX_BODY_BYTES} bytes")
    if not _same_origin(request):
        return _error(403, "FORBIDDEN", "cross-origin request")
    ip = _client_ip(request)
    if not _hit(f"lxsync:{ip}", RATE_LIMIT_HITS, RATE_LIMIT_WINDOW):
        return _error(429, "RATE_LIMITED")
    if create and not _hit(f"lxsync:new:{ip}", CREATE_LIMIT_HITS, CREATE_LIMIT_WINDOW):
        return _error(429, "RATE_LIMITED")
    return None


def _valid_progress(data: dict) -> bool:
    return isinstance(data, dict) and data.get("v") in (1, 2)


def _row(raw_code: str) -> LearningSync | None:
    code = normalize_code(raw_code)
    return LearningSync.objects.filter(code=code).first() if code else None


_RESPONSES = {
    403: SyncError,
    404: SyncError,
    413: SyncError,
    422: SyncError,
    429: SyncError,
}


@sync_router.post(
    "/learning/sync",
    response={201: SyncOut, **_RESPONSES},
    summary="Store learning progress behind a new random code (Learning v2 P6-06)",
)
def create_sync(request, payload: SyncIn):
    if blocked := _guard(request, create=True):
        return blocked
    if not _valid_progress(payload.data):
        return _error(422, "INVALID_PROGRESS", "data must be a progress object")
    prune()
    now = timezone.now()
    for _ in range(5):
        try:
            row = LearningSync.objects.create(code=new_code(), data=payload.data, used_at=now)
            break
        except IntegrityError:
            continue
    else:  # pragma: no cover - 31^12 codes
        return _error(503, "BUSY")
    return _json({"code": row.code, "rev": row.rev}, 201)


@sync_router.get(
    "/learning/sync/{code}",
    response={200: SyncOut, **_RESPONSES},
    summary="Read synced learning progress (Learning v2 P6-06)",
)
def read_sync(request, code: str):
    if blocked := _guard(request):
        return blocked
    row = _row(code)
    if row is None:
        return _error(404, "NOT_FOUND")
    now = timezone.now()
    if now - row.used_at > TOUCH_AFTER:
        LearningSync.objects.filter(pk=row.pk).update(used_at=now)
    return _json({"code": row.code, "rev": row.rev, "data": row.data})


@sync_router.put(
    "/learning/sync/{code}",
    response={200: SyncOut, 409: SyncOut, **_RESPONSES},
    summary="Replace synced learning progress if rev matches (Learning v2 P6-06)",
)
def write_sync(request, code: str, payload: SyncIn):
    if blocked := _guard(request):
        return blocked
    if not _valid_progress(payload.data):
        return _error(422, "INVALID_PROGRESS", "data must be a progress object")
    row = _row(code)
    if row is None:
        return _error(404, "NOT_FOUND")
    updated = LearningSync.objects.filter(pk=row.pk, rev=payload.rev).update(
        data=payload.data, rev=row.rev + 1, used_at=timezone.now()
    )
    if not updated:
        row.refresh_from_db()
        return _json({"code": row.code, "rev": row.rev, "data": row.data}, 409)
    return _json({"code": row.code, "rev": row.rev + 1})


@sync_router.delete(
    "/learning/sync/{code}",
    response={204: None, **_RESPONSES},
    summary="Delete synced learning progress (Learning v2 P6-06)",
)
def delete_sync(request, code: str):
    if blocked := _guard(request):
        return blocked
    row = _row(code)
    if row is None:
        return _error(404, "NOT_FOUND")
    row.delete()
    response = HttpResponse(status=204)
    response["Cache-Control"] = "no-store"
    return response
