"""Shared security primitives for the custom admin API (ADR-0026, ADM-1).

Same-origin session auth + CSRF + TOTP (django-otp) building blocks shared by
the auth API and the content admin API. Kept in one module so every admin
router enforces the identical security baseline.

Since AB-07 this module is also the SINGLE registry for the admin API's
stable error-code strings, the shared If-Match (optimistic-locking) helpers,
the audit-row writer, and the graph related-record family table. Feature
modules import tokens/helpers from here instead of redeclaring them; the
strings are wire contract and must never be renamed.
"""

from __future__ import annotations

import json
import re
import secrets
from datetime import UTC, datetime

from django.http import JsonResponse
from django.middleware.csrf import InvalidTokenFormat, _unmask_cipher_token

from apps.content.models import (
    Article,
    Book,
    Collection,
    Course,
    CreativeWork,
    Download,
    Landing,
    Lesson,
    Profile,
    Project,
    Publication,
    ResearchStatement,
    ResearchTopic,
    ResumeDocument,
    Series,
    Talk,
)
from apps.security.mfa import second_factor_satisfied
from apps.security.models import AuditLog
from apps.security.tokens import (
    extract_bearer_token,
    required_scope_for_request,
    resolve_admin_token,
    touch_admin_token,
)

# ---------------------------------------------------------------------------
# Stable error-code registry (wire contract - declare once, never rename).
# ---------------------------------------------------------------------------

# Security baseline (raised by the guards in this module).
AUTH_REQUIRED = "AUTH_REQUIRED"
FORBIDDEN = "FORBIDDEN"
OTP_REQUIRED = "OTP_REQUIRED"
CSRF_FAILED = "CSRF_FAILED"

# Shared ProblemDetails codes.
VALIDATION = "VALIDATION"
NOT_FOUND = "NOT_FOUND"
PRECONDITION_REQUIRED = "PRECONDITION_REQUIRED"
STALE_REVISION = "STALE_REVISION"

# Home composition (AB-02).
UNKNOWN_KEY = "UNKNOWN_KEY"
DUPLICATE_KEY = "DUPLICATE_KEY"
DUPLICATE_ORDER = "DUPLICATE_ORDER"
BAD_ENUM = "BAD_ENUM"
TOO_LONG = "TOO_LONG"

# Timeline records (AB-03).
BAD_TYPE = "BAD_TYPE"
INVALID_DETAIL_URL = "INVALID_DETAIL_URL"
BAD_WEIGHT = "BAD_WEIGHT"
UNKNOWN_ID = "UNKNOWN_ID"

# Media presentation (AB-04).
UNKNOWN_FIELD = "UNKNOWN_FIELD"
OUT_OF_RANGE = "OUT_OF_RANGE"
UNKNOWN_LICENSE = "UNKNOWN_LICENSE"

# Graph authoring (AB-05).
IMMUTABLE_ACTIVE = "IMMUTABLE_ACTIVE"
# Atlas taxonomy (Plan B Task 4): a protected taxonomy row cannot be deleted.
TAXONOMY_IN_USE = "TAXONOMY_IN_USE"
ALREADY_ACTIVE = "ALREADY_ACTIVE"
VALIDATION_BLOCKED = "VALIDATION_BLOCKED"
UNKNOWN_EDGE_ENDPOINT = "UNKNOWN_EDGE_ENDPOINT"
DUPLICATE_RELATED = "DUPLICATE_RELATED"
UNKNOWN_GROUP_MEMBER = "UNKNOWN_GROUP_MEMBER"
DUPLICATE_GROUP_MEMBER = "DUPLICATE_GROUP_MEMBER"

# Media deletion (G-E).
MEDIA_IN_USE = "MEDIA_IN_USE"

# Access, credits & growth (ADR-0013).
ACCESS_DENIED = "ACCESS_DENIED"
ENTITLEMENT_REQUIRED = "ENTITLEMENT_REQUIRED"
QUOTA_EXHAUSTED = "QUOTA_EXHAUSTED"
INSUFFICIENT_CREDITS = "INSUFFICIENT_CREDITS"
DAILY_SPEND_CAP_EXCEEDED = "DAILY_SPEND_CAP_EXCEEDED"
RESERVATION_NOT_FOUND = "RESERVATION_NOT_FOUND"
RESERVATION_INVALID_STATE = "RESERVATION_INVALID_STATE"
PROMO_INVALID = "PROMO_INVALID"
PROMO_EXPIRED = "PROMO_EXPIRED"
PROMO_EXHAUSTED = "PROMO_EXHAUSTED"
PROMO_ALREADY_USED = "PROMO_ALREADY_USED"
PROMO_NOT_APPLICABLE = "PROMO_NOT_APPLICABLE"
SELF_REFERRAL_FORBIDDEN = "SELF_REFERRAL_FORBIDDEN"
INSUFFICIENT_POINTS = "INSUFFICIENT_POINTS"
REWARD_OUT_OF_STOCK = "REWARD_OUT_OF_STOCK"
REWARD_LIMIT_REACHED = "REWARD_LIMIT_REACHED"
INVALID_AVATAR = "INVALID_AVATAR"


class AdminError(Exception):
    """Structured API error carrying status + Problem-Details-style body.

    ``issues`` is the Plan-B extension (Atlas write-blocked envelope): an
    optional list of camelCase issue dicts the graph/validation layers
    produce; ``None`` keeps the envelope byte-identical for every existing
    router (additive wire change, plan Task 4 step 3).
    """

    def __init__(
        self,
        status: int,
        code: str,
        message: str,
        fields: dict | None = None,
        issues: list | None = None,
    ):
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields or {}
        self.issues = issues


def _api_error_handler(request, exc):
    if isinstance(exc, AdminError):
        # ADR-0006 phase 1: the normalized envelope's ``field_errors`` is
        # always present ({} when empty) alongside the legacy ``fields`` key
        # (dual-key safety, mapping row 1). ``fields`` keeps its exact legacy
        # behavior. No ``request_id`` is fabricated.
        payload: dict = {
            "code": exc.code,
            "message": exc.message,
            "field_errors": dict(exc.fields or {}),
        }
        if exc.fields:
            payload["fields"] = exc.fields
        if getattr(exc, "issues", None):
            payload["issues"] = exc.issues
        return JsonResponse(payload, status=exc.status)
    return None


def _client_ip(request) -> str:
    return (request.META.get("REMOTE_ADDR") or "unknown")[:45]


_CONTENT_ROW_PATH = re.compile(
    r"/api/v1/admin/content/(?P<entity>[a-z_-]+)/(?P<pk>\d+)"
    r"(?P<sub>/case-study|/diagrams/\d+|/screenshots/\d+)?/?"
)
_RESUME_PATH = re.compile(r"/api/v1/admin/resumes/(?P<variant>[a-z]+)/(?P<locale>[a-z]+)/?")
_LIVE_STATUSES = ("published", "scheduled")


def _targets_live_row(request) -> bool:
    """True when a draft-level write would change what the public site shows.

    Saving a published content row re-publishes it, and a case-study save edits
    it in place, so both need ``publish``. Sending ``status: draft`` moves the
    row back to draft while its last publication keeps serving, so that stays a
    draft write. A resume has no such copy: any save takes the live one offline.
    """
    if match := _RESUME_PATH.fullmatch(request.path):
        return ResumeDocument.objects.filter(
            variant=match["variant"], locale=match["locale"], status__in=_LIVE_STATUSES
        ).exists()
    match = _CONTENT_ROW_PATH.fullmatch(request.path)
    if match is None:
        return False
    # Imported here: admin_content imports this module.
    from apps.api.admin_content import ENTITY_MODELS

    model = ENTITY_MODELS.get(match["entity"])
    if model is None:
        return False
    if not match["sub"] and _json_status(request) in ("draft", "review"):
        return False
    return model.objects.filter(pk=match["pk"], status__in=_LIVE_STATUSES).exists()


def _json_status(request) -> object:
    try:
        data = json.loads(request.body)
    except ValueError:
        return None
    return data.get("status") if isinstance(data, dict) else None


def _authenticate_bearer_token(request):
    """Resolve and scope-check a ``tm_adm_`` Bearer token when supplied.

    Returns the ``AdminApiToken`` instance when authenticated via Bearer header,
    or ``None`` when the request uses normal session auth.
    """
    cached = getattr(request, "_admin_api_token", None)
    if cached is not None:
        return cached
    raw = extract_bearer_token(request)
    if raw is None:
        return None
    record = resolve_admin_token(raw)
    if record is None:
        raise AdminError(401, AUTH_REQUIRED, "Invalid or expired API token.")
    needed = required_scope_for_request(request)
    if needed is None:
        raise AdminError(403, FORBIDDEN, "API tokens cannot use this endpoint.")
    if needed == "draft_write" and _targets_live_row(request):
        needed = "publish"
    scopes = record.scopes if isinstance(record.scopes, list) else []
    if needed not in scopes:
        raise AdminError(
            403,
            FORBIDDEN,
            f"API token lacks required scope '{needed}'.",
        )
    request._admin_api_token = record
    request.user = record.user
    touch_admin_token(record)
    return record


def _check_csrf(request) -> None:
    """Verify the same-origin CSRF token (ninja views are csrf_exempt at the
    Django middleware level, so we enforce CSRF explicitly for unsafe methods).

    Bearer-authenticated ``AdminApiToken`` requests are stateless and not
    subject to ambient-cookie CSRF, so they verify via token scope instead.
    Mirrors Django's CsrfViewMiddleware token check: unmask the header token and
    compare it constant-time with the csrftoken cookie.
    """
    if _authenticate_bearer_token(request) is not None:
        return
    header = request.META.get("HTTP_X_CSRFTOKEN", "")
    cookie = request.COOKIES.get("csrftoken", "")
    try:
        secret = _unmask_cipher_token(header)
    except InvalidTokenFormat:
        secret = ""
    if not secret or not cookie or not secrets.compare_digest(secret, cookie):
        raise AdminError(403, CSRF_FAILED, "CSRF token missing or invalid.")


def _require_staff_session(request) -> None:
    """Authenticated + staff guard (used by ``auth/me`` and login-less reads).

    Accepts either a scoped ``AdminApiToken`` Bearer header or an admin session.
    ADR-0012 privilege boundary: a session created by the member login
    (``/api/account/login``) carries ``member_session`` and is refused here
    whatever the user's ``is_staff`` flag says. Staff privilege is reachable
    only through the OTP-gated admin login (or an explicit staff API token),
    so the member path can never be used to escalate.
    """
    if _authenticate_bearer_token(request) is not None:
        return
    if not request.user.is_authenticated:
        raise AdminError(401, AUTH_REQUIRED, "Authentication is required.")
    if getattr(request, "session", None) is not None and request.session.get("member_session"):
        raise AdminError(403, FORBIDDEN, "Staff access is required.")
    if not request.user.is_staff:
        raise AdminError(403, FORBIDDEN, "Staff access is required.")


def _require_admin_otp(request) -> None:
    """Authenticated + staff guard; also needs a verified code when two-step
    sign-in is on for the account (unless authenticated via scoped API token)."""
    if _authenticate_bearer_token(request) is not None:
        return
    _require_staff_session(request)
    if not second_factor_satisfied(request.user):
        raise AdminError(403, OTP_REQUIRED, "A verified TOTP session is required.")


def _parse_positive_int(
    request, name: str, raw: str | None, default: int, max_value: int
) -> int:
    """Parse an integer query param; invalid/out-of-range returns 400 VALIDATION."""
    if raw is None or raw == "":
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        raise AdminError(400, VALIDATION, f"Invalid {name}.") from None
    if value < 1 or value > max_value:
        raise AdminError(
            400, VALIDATION, f"{name} must be between 1 and {max_value}."
        )
    return value


# ---------------------------------------------------------------------------
# If-Match (optimistic locking) helpers - one copy for every AB module.
# ---------------------------------------------------------------------------


def _format_revision(value: datetime) -> str:
    """ECMA-262 style ISO string at millisecond precision (JS Date safety)."""
    text = value.isoformat()
    if value.microsecond:
        text = text[:23] + text[26:]
    if text.endswith("+00:00"):
        text = text.removesuffix("+00:00") + "Z"
    return text


def _parse_revision(header: str | None) -> datetime | None:
    raw = (header or "").strip().strip('"')
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _revisions_match(expected: datetime, current: datetime) -> bool:
    """Compare both sides at millisecond precision (JS Date round-trip safety)."""
    try:
        expected_ms = expected.astimezone(UTC).replace(
            microsecond=(expected.microsecond // 1000) * 1000
        )
        current_ms = current.astimezone(UTC).replace(
            microsecond=(current.microsecond // 1000) * 1000
        )
    except (TypeError, ValueError):
        return False
    return expected_ms == current_ms


def _require_if_match(
    request,
    *,
    current: datetime | None,
    missing_message: str,
    stale_message: str,
) -> None:
    """Shared If-Match gate: 428 PRECONDITION_REQUIRED when the header is
    missing, 409 STALE_REVISION on revision mismatch.

    ``current`` is the resource revision (latest ``updated_at``). ``None``
    means "no rows yet", in which case only the literal empty revision
    (``If-Match: ""``) passes - the home-composition convention (AB-02).
    """
    header = request.headers.get("If-Match")
    if header is None:
        raise AdminError(428, PRECONDITION_REQUIRED, missing_message)
    raw = header.strip().strip('"')
    expected = _parse_revision(raw)
    if current is None:
        if expected is None and raw == "":
            return
        raise AdminError(409, STALE_REVISION, stale_message)
    if expected is None or not _revisions_match(expected, current):
        raise AdminError(409, STALE_REVISION, stale_message)


# ---------------------------------------------------------------------------
# Audit-row writer.
# ---------------------------------------------------------------------------


def _audit_log(
    request, *, action: str, model_name: str, object_id: str, detail: str
) -> None:
    """Single audit-row writer shared by every admin mutating endpoint."""
    token = getattr(request, "_admin_api_token", None)
    if token is not None:
        detail = f"[token:{token.prefix}] {detail}" if detail else f"[token:{token.prefix}]"
    AuditLog.objects.create(
        user=request.user,
        action=action,
        model_name=model_name,
        object_id=object_id,
        ip=_client_ip(request),
        detail=detail,
    )


# ---------------------------------------------------------------------------
# Graph related-record families (AB-05/AB-07).
# ---------------------------------------------------------------------------

# SYNC-GUARD: the related-record family table. BK-05 (apps/api/api.py,
# ``public_graph_payload``) derives the public family string as
# ``content_type.model`` (lowercase model name) at read time and composes edge
# ids as ``{source}->{target}:{relationType}``; it does not export a reusable
# helper, so the forward table (family -> model) lives here with the SAME
# lowercase keys the public read serves (one payload everywhere). When BK-05
# exports its mapping helper, import it here and delete this copy.
GRAPH_RELATED_FAMILIES: dict[str, type] = {
    "landing": Landing,
    "profile": Profile,
    "article": Article,
    "series": Series,
    "researchtopic": ResearchTopic,
    "researchstatement": ResearchStatement,
    "project": Project,
    "publication": Publication,
    "book": Book,
    "talk": Talk,
    "download": Download,
}

# Extended registry for content relation resolution (§I03)
CONTENT_RELATED_FAMILIES: dict[str, type] = {
    **GRAPH_RELATED_FAMILIES,
    "course": Course,
    "creativework": CreativeWork,
    "lesson": Lesson,
    "collection": Collection,
}


def _published_related_exists(family: str, record_id: str) -> bool:
    """Resolver for validate_graph_payload: published existence per family."""
    model = GRAPH_RELATED_FAMILIES.get(family)
    if model is None:
        return False
    try:
        pk = int(record_id)
    except (TypeError, ValueError):
        return False
    public = getattr(model.objects, "public", None)
    if public is None:
        return False
    return public().filter(pk=pk).exists()
