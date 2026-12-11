"""Admin promotions, referrals, point rules and rewards catalog (ADR-0013)."""

from __future__ import annotations

import datetime
import json
import uuid

from django.db.models import Q
from django.utils import timezone
from ninja import Router

from apps.access.models import MemberGroup, Plan
from apps.api.admin_common import (
    NOT_FOUND,
    VALIDATION,
    AdminError,
    _audit_log,
    _check_csrf,
    _parse_positive_int,
    _require_admin_otp,
)
from apps.growth.models import (
    DiscountType,
    PointEventType,
    PointRule,
    PromoCode,
    PromoKind,
    PromoRedemption,
    ReferralEvent,
    ReferralStatus,
    RewardCatalogItem,
    RewardKind,
    RewardPointLedgerEntry,
    RewardRedemption,
)
from apps.growth.services import (
    GrowthError,
    adjust_points,
    ensure_default_point_rules,
    generate_random_code,
    get_or_create_point_wallet,
    get_or_create_referral_code,
    get_referral_config,
    normalize_code,
)
from apps.membership.models import Account

admin_growth_router = Router(tags=["growth"])
MAX_PAGE_SIZE = 100


def _json_body(request) -> dict:
    try:
        parsed = json.loads(request.body or b"{}")
    except ValueError:
        raise AdminError(400, VALIDATION, "Invalid JSON body.") from None
    if not isinstance(parsed, dict):
        raise AdminError(400, VALIDATION, "A JSON object is required.")
    return parsed


def _parse_iso_dt(raw: object, field_name: str) -> datetime.datetime | None:
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise AdminError(400, VALIDATION, f"Invalid {field_name}.")
    try:
        dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise AdminError(400, VALIDATION, f"Invalid {field_name}.") from None
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, datetime.UTC)
    return dt


def _promo_out(row: PromoCode) -> dict:
    return {
        "id": row.pk,
        "code": row.code,
        "kind": row.kind,
        "titleFa": row.title_fa,
        "titleEn": row.title_en,
        "discountType": row.discount_type,
        "discountValue": row.discount_value,
        "maxDiscountAmount": row.max_discount_amount,
        "minOrderAmount": row.min_order_amount,
        "appliesToScopeType": row.applies_to_scope_type,
        "appliesToScopeKey": row.applies_to_scope_key,
        "firstPurchaseOnly": row.first_purchase_only,
        "creditAmount": row.credit_amount,
        "creditExpiresDays": row.credit_expires_days,
        "grantPlanSlug": row.grant_plan.slug if row.grant_plan else None,
        "grantGroupSlug": row.grant_group.slug if row.grant_group else None,
        "grantScopeType": row.grant_scope_type,
        "grantScopeKey": row.grant_scope_key,
        "grantDurationDays": row.grant_duration_days,
        "grantQuota": row.grant_quota,
        "assignedToAccountId": row.assigned_to_account_id,
        "maxUsesTotal": row.max_uses_total,
        "maxUsesPerAccount": row.max_uses_per_account,
        "usedCount": row.used_count,
        "startsAt": row.starts_at.isoformat() if row.starts_at else None,
        "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
        "isActive": row.is_active,
        "createdAt": row.created_at.isoformat(),
    }


def _apply_promo_fields(promo: PromoCode, payload: dict) -> None:
    if "titleFa" in payload:
        promo.title_fa = str(payload["titleFa"] or "")[:120]
    if "titleEn" in payload:
        promo.title_en = str(payload["titleEn"] or "")[:120]
    if "discountType" in payload:
        dt = str(payload["discountType"] or "")
        if dt and dt not in DiscountType.values:
            raise AdminError(400, VALIDATION, "Unknown discountType.")
        promo.discount_type = dt
    for camel, snake in (
        ("discountValue", "discount_value"),
        ("maxDiscountAmount", "max_discount_amount"),
        ("minOrderAmount", "min_order_amount"),
        ("appliesToScopeType", "applies_to_scope_type"),
        ("appliesToScopeKey", "applies_to_scope_key"),
        ("firstPurchaseOnly", "first_purchase_only"),
        ("creditAmount", "credit_amount"),
        ("creditExpiresDays", "credit_expires_days"),
        ("grantScopeType", "grant_scope_type"),
        ("grantScopeKey", "grant_scope_key"),
        ("grantDurationDays", "grant_duration_days"),
        ("grantQuota", "grant_quota"),
        ("maxUsesTotal", "max_uses_total"),
        ("maxUsesPerAccount", "max_uses_per_account"),
        ("isActive", "is_active"),
    ):
        if camel in payload:
            setattr(promo, snake, payload[camel])
    if "grantPlanSlug" in payload:
        slug = str(payload["grantPlanSlug"] or "").strip()
        promo.grant_plan = Plan.objects.filter(slug=slug).first() if slug else None
    if "grantGroupSlug" in payload:
        slug = str(payload["grantGroupSlug"] or "").strip()
        promo.grant_group = MemberGroup.objects.filter(slug=slug).first() if slug else None
    if "startsAt" in payload:
        dt = _parse_iso_dt(payload["startsAt"], "startsAt")
        if dt:
            promo.starts_at = dt
    if "expiresAt" in payload:
        promo.expires_at = _parse_iso_dt(payload["expiresAt"], "expiresAt")


# ---------------------------------------------------------------------------
# Promo codes
# ---------------------------------------------------------------------------


@admin_growth_router.get("/promotions/codes", summary="List promo, invite & discount codes")
def list_promo_codes(request):
    _require_admin_otp(request)
    qs = PromoCode.objects.select_related("grant_plan", "grant_group").all()
    kind = (request.GET.get("kind") or "").strip()
    if kind:
        qs = qs.filter(kind=kind)
    query = (request.GET.get("q") or "").strip()
    if query:
        qs = qs.filter(
            Q(code__icontains=query) | Q(title_fa__icontains=query) | Q(title_en__icontains=query)
        )
    return {"items": [_promo_out(r) for r in qs[:200]]}


@admin_growth_router.post(
    "/promotions/codes", response={201: dict}, summary="Create one promo code"
)
def create_promo_code(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    code = normalize_code(str(payload.get("code") or ""))
    if not code:
        code = generate_random_code(prefix="TM-", length=8)
    kind = str(payload.get("kind") or PromoKind.CREDIT_VOUCHER)
    if kind not in PromoKind.values:
        raise AdminError(400, VALIDATION, "Unknown promo kind.")
    if PromoCode.objects.filter(code=code).exists():
        raise AdminError(409, VALIDATION, "Promo code already exists.", {"code": ["taken"]})

    promo = PromoCode(code=code, kind=kind, created_by=request.user)
    _apply_promo_fields(promo, payload)
    promo.save()
    _audit_log(
        request,
        action="growth.promo_create",
        model_name="growth.promocode",
        object_id=str(promo.pk),
        detail=f"POST {request.path} -> 201 ({promo.code})",
    )
    return 201, {"promo": _promo_out(promo)}


@admin_growth_router.post(
    "/promotions/codes/bulk",
    response={201: dict},
    summary="Bulk-generate promo or invite codes",
)
def bulk_create_promo_codes(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    try:
        count = int(payload.get("count") or 0)
    except (TypeError, ValueError):
        raise AdminError(400, VALIDATION, "count must be an integer.") from None
    if count < 1 or count > 200:
        raise AdminError(400, VALIDATION, "count must be between 1 and 200.")
    kind = str(payload.get("kind") or PromoKind.INVITE)
    if kind not in PromoKind.values:
        raise AdminError(400, VALIDATION, "Unknown promo kind.")
    prefix = normalize_code(str(payload.get("prefix") or ""))[:16]

    created: list[PromoCode] = []
    for _ in range(count):
        candidate = generate_random_code(prefix=prefix, length=8)
        while PromoCode.objects.filter(code=candidate).exists():
            candidate = generate_random_code(prefix=prefix, length=8)
        promo = PromoCode(code=candidate, kind=kind, created_by=request.user)
        _apply_promo_fields(promo, payload)
        promo.save()
        created.append(promo)

    _audit_log(
        request,
        action="growth.promo_bulk_create",
        model_name="growth.promocode",
        object_id=str(created[0].pk) if created else "",
        detail=f"POST {request.path} -> 201 (count={len(created)})",
    )
    return 201, {"items": [_promo_out(p) for p in created]}


@admin_growth_router.patch("/promotions/codes/{int:promo_id}", summary="Update a promo code")
def update_promo_code(request, promo_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    promo = PromoCode.objects.filter(pk=promo_id).first()
    if promo is None:
        raise AdminError(404, NOT_FOUND, "No such promo code.")
    _apply_promo_fields(promo, _json_body(request))
    promo.save()
    _audit_log(
        request,
        action="growth.promo_update",
        model_name="growth.promocode",
        object_id=str(promo.pk),
        detail=f"PATCH {request.path} -> 200 ({promo.code})",
    )
    return {"promo": _promo_out(promo)}


@admin_growth_router.delete(
    "/promotions/codes/{int:promo_id}",
    response={204: None},
    summary="Deactivate or delete an unused promo code",
)
def delete_promo_code(request, promo_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    promo = PromoCode.objects.filter(pk=promo_id).first()
    if promo is None:
        raise AdminError(404, NOT_FOUND, "No such promo code.")
    if PromoRedemption.objects.filter(promo_code=promo).exists():
        promo.is_active = False
        promo.save(update_fields=["is_active", "updated_at"])
    else:
        promo.delete()
    _audit_log(
        request,
        action="growth.promo_delete",
        model_name="growth.promocode",
        object_id=str(promo_id),
        detail=f"DELETE {request.path} -> 204",
    )
    return 204, None


@admin_growth_router.get(
    "/promotions/codes/{int:promo_id}/redemptions",
    summary="Redemption history for one promo code",
)
def promo_redemptions(request, promo_id: int):
    _require_admin_otp(request)
    if not PromoCode.objects.filter(pk=promo_id).exists():
        raise AdminError(404, NOT_FOUND, "No such promo code.")
    rows = PromoRedemption.objects.filter(promo_code_id=promo_id).select_related(
        "account__user"
    )[:100]
    return {
        "items": [
            {
                "id": r.pk,
                "memberId": r.account_id,
                "memberEmail": r.account.user.email,
                "grantedCredits": r.granted_credits,
                "grantedEntitlementId": r.granted_entitlement_id,
                "discountApplied": r.discount_applied,
                "redeemedAt": r.redeemed_at.isoformat(),
            }
            for r in rows
        ]
    }


# ---------------------------------------------------------------------------
# Referral config & events
# ---------------------------------------------------------------------------


def _ref_config_out(cfg) -> dict:
    return {
        "isEnabled": cfg.is_enabled,
        "referrerCredits": cfg.referrer_credits,
        "referredCredits": cfg.referred_credits,
        "referrerPoints": cfg.referrer_points,
        "referredPoints": cfg.referred_points,
        "creditExpiresDays": cfg.credit_expires_days,
        "requireEmailVerified": cfg.require_email_verified,
        "maxRewardedReferralsPerAccount": cfg.max_rewarded_referrals_per_account,
        "updatedAt": cfg.updated_at.isoformat(),
    }


@admin_growth_router.get("/promotions/referral-config", summary="Get referral program config")
def get_admin_referral_config(request):
    _require_admin_otp(request)
    return {"config": _ref_config_out(get_referral_config())}


@admin_growth_router.put("/promotions/referral-config", summary="Update referral program config")
def update_admin_referral_config(request):
    _require_admin_otp(request)
    _check_csrf(request)
    cfg = get_referral_config()
    payload = _json_body(request)
    for camel, snake in (
        ("isEnabled", "is_enabled"),
        ("referrerCredits", "referrer_credits"),
        ("referredCredits", "referred_credits"),
        ("referrerPoints", "referrer_points"),
        ("referredPoints", "referred_points"),
        ("creditExpiresDays", "credit_expires_days"),
        ("requireEmailVerified", "require_email_verified"),
        ("maxRewardedReferralsPerAccount", "max_rewarded_referrals_per_account"),
    ):
        if camel in payload:
            setattr(cfg, snake, payload[camel])
    cfg.save()
    _audit_log(
        request,
        action="growth.referral_config_update",
        model_name="growth.referralconfig",
        object_id=str(cfg.pk),
        detail=f"PUT {request.path} -> 200",
    )
    return {"config": _ref_config_out(cfg)}


@admin_growth_router.get("/promotions/referrals", summary="List referral events")
def list_admin_referrals(request):
    _require_admin_otp(request)
    params = request.GET
    page = _parse_positive_int(request, "page", params.get("page"), 1, 10_000)
    size = _parse_positive_int(request, "pageSize", params.get("pageSize"), 25, MAX_PAGE_SIZE)
    qs = ReferralEvent.objects.select_related("referrer__user", "referred__user").all()
    status = (params.get("status") or "").strip()
    if status:
        qs = qs.filter(status=status)
    total = qs.count()
    start = (page - 1) * size
    rows = list(qs[start : start + size])
    return {
        "items": [
            {
                "id": r.pk,
                "referrerId": r.referrer_id,
                "referrerEmail": r.referrer.user.email,
                "referredId": r.referred_id,
                "referredEmail": r.referred.user.email,
                "codeUsed": r.code_used,
                "status": r.status,
                "referrerCreditsGranted": r.referrer_credits_granted,
                "referredCreditsGranted": r.referred_credits_granted,
                "referrerPointsGranted": r.referrer_points_granted,
                "referredPointsGranted": r.referred_points_granted,
                "rejectionReason": r.rejection_reason,
                "createdAt": r.created_at.isoformat(),
                "rewardedAt": r.rewarded_at.isoformat() if r.rewarded_at else None,
            }
            for r in rows
        ],
        "page": page,
        "pageSize": size,
        "total": total,
    }


@admin_growth_router.post(
    "/promotions/referrals/{int:event_id}/reject",
    summary="Reject a suspicious referral event",
)
def reject_referral_event(request, event_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = ReferralEvent.objects.filter(pk=event_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such referral event.")
    payload = _json_body(request)
    reason = str(payload.get("reason") or "").strip() or "Rejected by staff"
    row.status = ReferralStatus.REJECTED
    row.rejection_reason = reason[:160]
    row.save(update_fields=["status", "rejection_reason"])
    _audit_log(
        request,
        action="growth.referral_reject",
        model_name="growth.referralevent",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> 200",
    )
    return {"status": row.status, "rejectionReason": row.rejection_reason}


# ---------------------------------------------------------------------------
# Points & Rewards Catalog
# ---------------------------------------------------------------------------


def _catalog_out(row: RewardCatalogItem) -> dict:
    return {
        "id": row.pk,
        "slug": row.slug,
        "titleFa": row.title_fa,
        "titleEn": row.title_en,
        "descriptionFa": row.description_fa,
        "descriptionEn": row.description_en,
        "pointsCost": row.points_cost,
        "rewardKind": row.reward_kind,
        "config": row.config,
        "maxRedemptionsPerAccount": row.max_redemptions_per_account,
        "stockTotal": row.stock_total,
        "redeemedCount": row.redeemed_count,
        "isActive": row.is_active,
        "sortOrder": row.sort_order,
    }


@admin_growth_router.get(
    "/members/{int:member_id}/points",
    summary="Member points, referral & rewards",
)
def admin_member_points(request, member_id: int):
    _require_admin_otp(request)
    account = Account.objects.filter(pk=member_id).first()
    if account is None:
        raise AdminError(404, NOT_FOUND, "No such member.")
    wallet = get_or_create_point_wallet(account)
    ref_code = get_or_create_referral_code(account)
    referred_by = (
        ReferralEvent.objects.filter(referred=account).select_related("referrer__user").first()
    )
    referrals_sent = list(
        ReferralEvent.objects.filter(referrer=account).select_related("referred__user")[:30]
    )
    ledger = list(RewardPointLedgerEntry.objects.filter(wallet=wallet)[:50])
    personal_promos = list(PromoCode.objects.filter(assigned_to_account=account)[:30])
    return {
        "wallet": {
            "balance": int(wallet.balance_cached),
            "lifetimeEarned": int(wallet.lifetime_earned),
            "lifetimeSpent": int(wallet.lifetime_spent),
        },
        "referralCode": ref_code.code,
        "referredBy": (
            {
                "memberId": referred_by.referrer_id,
                "email": referred_by.referrer.user.email,
                "status": referred_by.status,
            }
            if referred_by
            else None
        ),
        "referralsSent": [
            {
                "id": e.pk,
                "referredId": e.referred_id,
                "referredEmail": e.referred.user.email,
                "status": e.status,
                "createdAt": e.created_at.isoformat(),
            }
            for e in referrals_sent
        ],
        "ledger": [
            {
                "id": e.pk,
                "eventType": e.event_type,
                "delta": int(e.delta),
                "balanceAfter": int(e.balance_after),
                "note": e.note,
                "createdAt": e.created_at.isoformat(),
            }
            for e in ledger
        ],
        "personalCodes": [_promo_out(p) for p in personal_promos],
    }


@admin_growth_router.post(
    "/members/{int:member_id}/points/adjust",
    summary="Manually adjust a member's reward points",
)
def admin_adjust_member_points(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = Account.objects.filter(pk=member_id).first()
    if account is None:
        raise AdminError(404, NOT_FOUND, "No such member.")
    payload = _json_body(request)
    try:
        delta = int(payload.get("delta"))
    except (TypeError, ValueError):
        raise AdminError(400, VALIDATION, "Integer delta is required.") from None
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise AdminError(400, VALIDATION, "reason is required.", {"reason": ["required"]})
    idem = str(payload.get("idempotencyKey") or f"admin_pt:{request.user.pk}:{uuid.uuid4()}")
    try:
        adjust_points(
            account,
            delta=delta,
            event_type=PointEventType.ADMIN_GRANT if delta > 0 else PointEventType.ADJUSTMENT,
            idempotency_key=idem,
            note=reason,
            actor=request.user,
        )
    except GrowthError as exc:
        raise AdminError(exc.status, exc.code, exc.message) from None

    _audit_log(
        request,
        action="member.points_adjust",
        model_name="growth.rewardpointwallet",
        object_id=str(account.pk),
        detail=f"POST {request.path} -> 200 (delta={delta})",
    )
    wallet = get_or_create_point_wallet(account)
    return {
        "wallet": {
            "balance": int(wallet.balance_cached),
            "lifetimeEarned": int(wallet.lifetime_earned),
            "lifetimeSpent": int(wallet.lifetime_spent),
        }
    }


@admin_growth_router.get("/rewards/rules", summary="List server-verified point rules")
def list_point_rules(request):
    _require_admin_otp(request)
    ensure_default_point_rules()
    return {
        "items": [
            {
                "id": r.pk,
                "eventType": r.event_type,
                "titleFa": r.title_fa,
                "titleEn": r.title_en,
                "pointsAwarded": r.points_awarded,
                "dailyCapPoints": r.daily_cap_points,
                "isActive": r.is_active,
            }
            for r in PointRule.objects.all()
        ]
    }


@admin_growth_router.put("/rewards/rules", summary="Update server-verified point rules")
def update_point_rules(request):
    _require_admin_otp(request)
    _check_csrf(request)
    ensure_default_point_rules()
    payload = _json_body(request)
    items = payload.get("items")
    if not isinstance(items, list):
        raise AdminError(400, VALIDATION, "items list is required.")
    for entry in items:
        if not isinstance(entry, dict):
            continue
        ev = str(entry.get("eventType") or "").strip()
        if not ev:
            continue
        PointRule.objects.update_or_create(
            event_type=ev,
            defaults={
                "title_fa": str(entry.get("titleFa") or ev)[:120],
                "title_en": str(entry.get("titleEn") or ev)[:120],
                "points_awarded": max(0, int(entry.get("pointsAwarded") or 0)),
                "daily_cap_points": entry.get("dailyCapPoints"),
                "is_active": entry.get("isActive", True) is True,
            },
        )
    _audit_log(
        request,
        action="growth.point_rules_update",
        model_name="growth.pointrule",
        object_id="rules",
        detail=f"PUT {request.path} -> 200",
    )
    return list_point_rules(request)


@admin_growth_router.get("/rewards/catalog", summary="List reward catalog items")
def list_reward_catalog(request):
    _require_admin_otp(request)
    return {"items": [_catalog_out(c) for c in RewardCatalogItem.objects.all()]}


@admin_growth_router.post(
    "/rewards/catalog", response={201: dict}, summary="Create a reward catalog item"
)
def create_reward_catalog_item(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    slug = str(payload.get("slug") or "").strip().lower()
    title_fa = str(payload.get("titleFa") or "").strip()
    title_en = str(payload.get("titleEn") or "").strip()
    kind = str(payload.get("rewardKind") or "")
    if not slug or not title_fa or not title_en or kind not in RewardKind.values:
        raise AdminError(400, VALIDATION, "slug, titles and valid rewardKind are required.")
    if RewardCatalogItem.objects.filter(slug=slug).exists():
        raise AdminError(409, VALIDATION, "slug already exists.", {"slug": ["taken"]})

    row = RewardCatalogItem.objects.create(
        slug=slug,
        title_fa=title_fa[:120],
        title_en=title_en[:120],
        description_fa=str(payload.get("descriptionFa") or ""),
        description_en=str(payload.get("descriptionEn") or ""),
        points_cost=max(1, int(payload.get("pointsCost") or 1)),
        reward_kind=kind,
        config=payload.get("config") if isinstance(payload.get("config"), dict) else {},
        max_redemptions_per_account=payload.get("maxRedemptionsPerAccount"),
        stock_total=payload.get("stockTotal"),
        is_active=payload.get("isActive", True) is True,
        sort_order=int(payload.get("sortOrder") or 0),
    )
    _audit_log(
        request,
        action="growth.reward_create",
        model_name="growth.rewardcatalogitem",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> 201 ({row.slug})",
    )
    return 201, {"item": _catalog_out(row)}


@admin_growth_router.patch("/rewards/catalog/{int:item_id}", summary="Update a reward catalog item")
def update_reward_catalog_item(request, item_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = RewardCatalogItem.objects.filter(pk=item_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such reward item.")
    payload = _json_body(request)
    for camel, snake in (
        ("titleFa", "title_fa"),
        ("titleEn", "title_en"),
        ("descriptionFa", "description_fa"),
        ("descriptionEn", "description_en"),
        ("pointsCost", "points_cost"),
        ("config", "config"),
        ("maxRedemptionsPerAccount", "max_redemptions_per_account"),
        ("stockTotal", "stock_total"),
        ("isActive", "is_active"),
        ("sortOrder", "sort_order"),
    ):
        if camel in payload:
            setattr(row, snake, payload[camel])
    row.save()
    _audit_log(
        request,
        action="growth.reward_update",
        model_name="growth.rewardcatalogitem",
        object_id=str(row.pk),
        detail=f"PATCH {request.path} -> 200 ({row.slug})",
    )
    return {"item": _catalog_out(row)}


@admin_growth_router.delete(
    "/rewards/catalog/{int:item_id}",
    response={204: None},
    summary="Deactivate or delete a reward catalog item",
)
def delete_reward_catalog_item(request, item_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = RewardCatalogItem.objects.filter(pk=item_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such reward item.")
    if RewardRedemption.objects.filter(item=row).exists():
        row.is_active = False
        row.save(update_fields=["is_active", "updated_at"])
    else:
        row.delete()
    _audit_log(
        request,
        action="growth.reward_delete",
        model_name="growth.rewardcatalogitem",
        object_id=str(item_id),
        detail=f"DELETE {request.path} -> 204",
    )
    return 204, None


@admin_growth_router.get("/rewards/redemptions", summary="Global reward redemption history")
def list_reward_redemptions(request):
    _require_admin_otp(request)
    rows = RewardRedemption.objects.select_related(
        "item", "account__user", "issued_promo_code"
    )[:100]
    return {
        "items": [
            {
                "id": r.pk,
                "memberId": r.account_id,
                "memberEmail": r.account.user.email,
                "itemSlug": r.item.slug,
                "titleFa": r.item.title_fa,
                "titleEn": r.item.title_en,
                "pointsSpent": r.points_spent,
                "issuedCode": r.issued_promo_code.code if r.issued_promo_code else None,
                "grantedCredits": r.granted_credits,
                "createdAt": r.created_at.isoformat(),
            }
            for r in rows
        ]
    }
