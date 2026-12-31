"""Scoped Bearer token helpers for ``/api/v1/admin/*`` automation (MCP / CLI).

Token format: ``tm_adm_<urlsafe_b64>`` (~50 chars). Only the SHA-256 hex digest
and a 12-character display prefix are persisted. Browser session/CSRF/MFA paths
are unaffected.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import timedelta

from django.utils import timezone

from apps.security.models import ADMIN_API_TOKEN_SCOPES, AdminApiToken

TOKEN_PREFIX = "tm_adm_"
DEFAULT_TOKEN_SCOPES: tuple[str, ...] = ("read", "draft_write", "media_upload")
_VALID_SCOPES = frozenset(ADMIN_API_TOKEN_SCOPES)
_PUBLISH_STATUSES = frozenset(
    {
        "publish",
        "published",
        "unpublish",
        "archive",
        "archived",
        "schedule",
        "scheduled",
    }
)


def hash_admin_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def parse_scopes(raw: str | list[str] | tuple[str, ...]) -> list[str]:
    if isinstance(raw, str):
        items = [part.strip() for part in raw.split(",") if part.strip()]
    else:
        items = [str(part).strip() for part in raw if str(part).strip()]
    if not items:
        raise ValueError("At least one scope is required.")
    invalid = [item for item in items if item not in _VALID_SCOPES]
    if invalid:
        raise ValueError(
            f"Invalid scope(s): {', '.join(invalid)}. "
            f"Allowed: {', '.join(ADMIN_API_TOKEN_SCOPES)}."
        )
    # Preserve canonical order and deduplicate.
    return [scope for scope in ADMIN_API_TOKEN_SCOPES if scope in items]


def issue_admin_token(
    *,
    user,
    name: str,
    scopes: list[str] | tuple[str, ...] | str = DEFAULT_TOKEN_SCOPES,
    days: int | None = None,
) -> tuple[AdminApiToken, str]:
    """Create a persisted ``AdminApiToken`` and return ``(instance, raw_token)``."""
    if not getattr(user, "is_staff", False) or not getattr(user, "is_active", False):
        raise ValueError("Admin API tokens require an active staff user.")
    clean_name = (name or "").strip()
    if not clean_name:
        raise ValueError("Token name must not be empty.")
    if days is not None and days < 1:
        raise ValueError("Token expiry days must be >= 1.")

    normalized_scopes = parse_scopes(scopes)
    # Retry only in the astronomically unlikely event of a prefix collision.
    for _ in range(5):
        raw_token = f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        prefix = raw_token[:12]
        if not AdminApiToken.objects.filter(prefix=prefix).exists():
            break
    else:
        raise RuntimeError("Could not generate a unique token prefix.")

    expires_at = timezone.now() + timedelta(days=days) if days is not None else None
    record = AdminApiToken.objects.create(
        user=user,
        name=clean_name,
        prefix=prefix,
        token_hash=hash_admin_token(raw_token),
        scopes=normalized_scopes,
        expires_at=expires_at,
    )
    return record, raw_token


def extract_bearer_token(request) -> str | None:
    """Return raw Bearer token string when header carries a ``tm_adm_`` token."""
    auth = request.META.get("HTTP_AUTHORIZATION", "")
    if not auth or not isinstance(auth, str):
        return None
    parts = auth.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    if not token.startswith(TOKEN_PREFIX):
        return None
    return token


def resolve_admin_token(raw_token: str) -> AdminApiToken | None:
    """Look up and validate an active, unrevoked, non-expired admin API token."""
    if not raw_token or not raw_token.startswith(TOKEN_PREFIX):
        return None
    digest = hash_admin_token(raw_token)
    record = (
        AdminApiToken.objects.select_related("user")
        .filter(token_hash=digest)
        .first()
    )
    if record is None:
        return None
    if record.revoked_at is not None:
        return None
    if record.expires_at is not None and record.expires_at <= timezone.now():
        return None
    user = record.user
    if not user.is_active or not user.is_staff:
        return None
    return record


def _body_requests_publish(request) -> bool:
    """Detect publish/lifecycle status flips inside JSON bodies.

    The content type is ignored on purpose: Ninja parses the body as JSON
    whatever the header says, so trusting it would let a caller hide the flip.
    A body that cannot be read or parsed here counts as a publish request.
    """
    try:
        raw = request.body
        data = json.loads(raw) if raw else None
    except Exception:  # noqa: BLE001 — unreadable body fails closed
        return True
    if not isinstance(data, dict):
        return False
    return any(
        isinstance(value, str) and value.strip().lower() in _PUBLISH_STATUSES
        for value in (data.get("status"), data.get("to"), data.get("action"))
    )


# Every mutating admin route, first match wins, relative to ``/api/v1/admin/``.
# A route that is missing here is refused to tokens; it is never assumed to be
# a draft write. ``/auth/*`` is left out on purpose: sign-in, password and
# two-step settings belong to a person in a browser session.
_MUTATION_SCOPES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern), scope)
    for pattern, scope in (
        # People, access and money.
        (r"(members|access|plans|credits|promotions|rewards)(/.*)?", "members_admin"),
        # Uploading a new file; nothing public points at it yet.
        (r"media", "media_upload"),
        # Drafts: none of these change what the public site serves. The caller
        # still needs ``publish`` when the body asks for it or the row is live.
        (r"content/profile/\d+/sibling-locale", "draft_write"),
        (r"content/project/\d+/(case-study|(diagrams|screenshots)/\d+)", "draft_write"),
        (r"content/[a-z_-]+/\d+/(preview-link|revisions(/\d+/restore)?)", "draft_write"),
        (r"content/[a-z_-]+/bulk-(publish|archive)", "publish"),
        (r"content/[a-z_-]+/\d+/transition", "publish"),
        (r"content/[a-z_-]+(/\d+)?", "draft_write"),
        (r"composition(/\d+)?", "draft_write"),
        (r"resumes/[a-z]+/[a-z]+", "draft_write"),
        (r"site/(fa|en)", "draft_write"),
        (r"home-modules/[a-z]+/validate", "draft_write"),
        (r"learning/courses/\d+/(import/(preview|commit)|sibling)", "draft_write"),
        (r"learning/lessons/\d+/sibling", "draft_write"),
        (r"learning/parity", "draft_write"),
        (r"(atlas|graph)/versions/[^/]+/(activate|archive)", "publish"),
        (r"(atlas|graph)/versions(/.*)?", "draft_write"),
        # The rest of the content admin writes straight to live data.
        (
            r"(media|site|home-modules|timeline|featured|tags|learning|atlas|publication-jobs)/?.*",
            "publish",
        ),
    )
)
_ADMIN_PREFIX = "/api/v1/admin/"


def required_scope_for_request(request) -> str | None:
    """Scope an ``AdminApiToken`` needs for this request; ``None`` means refused."""
    method = (request.method or "GET").upper()
    if method in ("GET", "HEAD", "OPTIONS"):
        return "read"
    path = request.path or ""
    if not path.startswith(_ADMIN_PREFIX):
        return None
    relative = path.removeprefix(_ADMIN_PREFIX).rstrip("/")
    for pattern, scope in _MUTATION_SCOPES:
        if pattern.fullmatch(relative):
            if scope == "draft_write" and _body_requests_publish(request):
                return "publish"
            return scope
    return None


def touch_admin_token(record: AdminApiToken) -> None:
    """Record last_used_at without failing the request on transient DB contention."""
    now = timezone.now()
    if record.last_used_at is None or (now - record.last_used_at) > timedelta(seconds=60):
        AdminApiToken.objects.filter(pk=record.pk).update(last_used_at=now)
