"""Public/member access & entitlements API — ``/api/account/*`` (ADR-0013)."""

from __future__ import annotations

import json

from django.db.models import Q
from django.http import HttpRequest, JsonResponse
from django.utils import timezone
from ninja import Router

from apps.access.evaluator import AccessTarget, evaluate_many
from apps.access.guards import resolve_request_account
from apps.access.models import Entitlement, MemberGroupMembership
from apps.api.admin_common import AdminError
from apps.membership.models import Account, AccountState

public_access_router = Router()

MAX_TARGETS = 100
MAX_BODY_BYTES = 32 * 1024


def _json(payload: dict, status: int = 200) -> JsonResponse:
    response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _body(request: HttpRequest) -> dict:
    if len(request.body or b"") > MAX_BODY_BYTES:
        raise AdminError(413, "PAYLOAD_TOO_LARGE", f"at most {MAX_BODY_BYTES} bytes")
    try:
        parsed = json.loads(request.body or b"{}")
    except ValueError:
        raise AdminError(400, "VALIDATION", "Invalid JSON body.") from None
    if not isinstance(parsed, dict):
        raise AdminError(400, "VALIDATION", "A JSON object is required.")
    return parsed


def _require_member(request: HttpRequest) -> Account:
    if not request.user.is_authenticated:
        raise AdminError(401, "AUTH_REQUIRED", "Sign in first.")
    account = Account.objects.filter(user=request.user).select_related("user").first()
    if account is None:
        raise AdminError(403, "FORBIDDEN", "This user has no member account.")
    if account.state == AccountState.SUSPENDED:
        raise AdminError(403, "ACCOUNT_SUSPENDED", "This account is suspended.")
    if account.state == AccountState.CLOSED:
        raise AdminError(403, "ACCOUNT_CLOSED", "This account is closed.")
    return account


def serialize_entitlement(row: Entitlement) -> dict:
    now = timezone.now()
    return {
        "id": row.pk,
        "scopeType": row.scope_type,
        "scopeKey": row.scope_key,
        "planSlug": row.plan.slug if row.plan else None,
        "planTitleFa": row.plan.title_fa if row.plan else None,
        "planTitleEn": row.plan.title_en if row.plan else None,
        "groupSlug": row.group.slug if row.group else None,
        "groupNameFa": row.group.name_fa if row.group else None,
        "groupNameEn": row.group.name_en if row.group else None,
        "source": row.source,
        "quotaTotal": row.quota_total,
        "quotaUsed": row.quota_used,
        "quotaRemaining": row.quota_remaining,
        "startsAt": row.starts_at.isoformat() if row.starts_at else None,
        "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
        "revokedAt": row.revoked_at.isoformat() if row.revoked_at else None,
        "isActive": row.is_currently_valid(now),
        "reason": row.reason,
    }


@public_access_router.get("/account/entitlements", summary="Member's groups and entitlements")
def account_entitlements(request: HttpRequest):
    account = _require_member(request)
    memberships = list(
        MemberGroupMembership.objects.filter(account=account, group__is_active=True)
        .select_related("group")
        .order_by("group__slug")
    )
    group_ids = [m.group_id for m in memberships]
    owner_q = Q(account=account)
    if group_ids:
        owner_q |= Q(group_id__in=group_ids)
    entitlements = list(
        Entitlement.objects.filter(owner_q)
        .select_related("plan", "group")
        .order_by("-created_at")
    )
    return _json(
        {
            "groups": [
                {
                    "id": m.group_id,
                    "slug": m.group.slug,
                    "nameFa": m.group.name_fa,
                    "nameEn": m.group.name_en,
                    "role": m.role,
                    "joinedAt": m.joined_at.isoformat(),
                }
                for m in memberships
            ],
            "entitlements": [serialize_entitlement(e) for e in entitlements],
        }
    )


@public_access_router.post("/account/access/check", summary="Batch-check access decisions")
def account_access_check(request: HttpRequest):
    payload = _body(request)
    raw_targets = payload.get("targets")
    if not isinstance(raw_targets, list) or len(raw_targets) > MAX_TARGETS:
        raise AdminError(
            422,
            "VALIDATION",
            f"targets must be a list of at most {MAX_TARGETS} items.",
            {"targets": ["invalid"]},
        )
    targets: list[AccessTarget] = []
    for item in raw_targets:
        if not isinstance(item, dict):
            raise AdminError(422, "VALIDATION", "Each target must be an object.")
        t_type = str(item.get("targetType") or "").strip()
        t_key = str(item.get("targetKey") or "").strip()
        chapter_key = str(item.get("chapterKey") or "").strip() or None
        if not t_type or not t_key:
            raise AdminError(422, "VALIDATION", "targetType and targetKey are required.")
        targets.append(AccessTarget(target_type=t_type, target_key=t_key, chapter_key=chapter_key))

    account = resolve_request_account(request)
    is_member_session = bool(
        getattr(request, "session", None) is not None and request.session.get("member_session")
    )
    user = None if is_member_session else getattr(request, "user", None)
    decisions = evaluate_many(account, targets, user=user)
    return _json({"decisions": [d.to_dict() for d in decisions]})
