"""Public/member promotions, referrals, reward points & catalog APIs (ADR-0013)."""

from __future__ import annotations

import json

from django.conf import settings as django_settings
from django.http import HttpRequest, JsonResponse
from ninja import Router

from apps.api.admin_common import AdminError, _check_csrf, _client_ip
from apps.growth.models import (
    PointRule,
    PromoCode,
    ReferralEvent,
    RewardCatalogItem,
    RewardPointLedgerEntry,
    RewardRedemption,
)
from apps.growth.services import (
    GrowthError,
    ensure_default_point_rules,
    get_or_create_point_wallet,
    get_or_create_referral_code,
    get_referral_config,
    redeem_promo_code,
    redeem_reward_item,
    validate_discount_code,
)
from apps.membership.models import Account, AccountState
from apps.membership.throttle import allow

public_growth_router = Router()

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


def _mask_email(email: str) -> str:
    local, _, domain = (email or "").partition("@")
    if not domain:
        return "***"
    prefix = local[:1] if local else "*"
    return f"{prefix}***@{domain}"


def _serialize_personal_promo(row: PromoCode) -> dict:
    return {
        "id": row.pk,
        "code": row.code,
        "kind": row.kind,
        "titleFa": row.title_fa,
        "titleEn": row.title_en,
        "discountType": row.discount_type,
        "discountValue": row.discount_value,
        "maxDiscountAmount": row.max_discount_amount,
        "appliesToScopeType": row.applies_to_scope_type,
        "appliesToScopeKey": row.applies_to_scope_key,
        "usedCount": row.used_count,
        "maxUsesTotal": row.max_uses_total,
        "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
        "isActive": row.is_active,
        "createdAt": row.created_at.isoformat(),
    }


@public_growth_router.post(
    "/account/promos/redeem",
    summary="Redeem a voucher, invite or grant code",
)
def account_promo_redeem(request: HttpRequest):
    account = _require_member(request)
    _check_csrf(request)
    if not allow("promo_redeem", str(account.pk)) or not allow(
        "promo_redeem_ip", _client_ip(request)
    ):
        raise AdminError(429, "RATE_LIMITED", "Too many promo attempts. Try again later.")
    payload = _body(request)
    code = str(payload.get("code") or "")
    if not code.strip():
        raise AdminError(422, "VALIDATION", "code is required.", {"code": ["required"]})
    try:
        red = redeem_promo_code(account, code)
    except GrowthError as exc:
        raise AdminError(exc.status, exc.code, exc.message) from None
    return _json(
        {
            "redemption": {
                "id": red.pk,
                "code": red.promo_code.code,
                "kind": red.promo_code.kind,
                "grantedCredits": red.granted_credits,
                "grantedEntitlementId": red.granted_entitlement_id,
                "redeemedAt": red.redeemed_at.isoformat(),
            }
        }
    )


@public_growth_router.post("/account/promos/validate", summary="Preview a discount code")
def account_promo_validate(request: HttpRequest):
    account = _require_member(request)
    _check_csrf(request)
    if not allow("promo_validate", str(account.pk)):
        raise AdminError(429, "RATE_LIMITED", "Too many validation attempts.")
    payload = _body(request)
    code = str(payload.get("code") or "")
    scope_type = str(payload.get("scopeType") or "all").strip()
    scope_key = str(payload.get("scopeKey") or "").strip()
    try:
        order_amount = int(payload.get("orderAmount") or 0)
    except (TypeError, ValueError):
        raise AdminError(422, "VALIDATION", "orderAmount must be an integer.") from None
    try:
        result = validate_discount_code(
            account,
            code,
            scope_type=scope_type,
            scope_key=scope_key,
            order_amount=max(0, order_amount),
        )
    except GrowthError as exc:
        raise AdminError(exc.status, exc.code, exc.message) from None
    return _json(result)


@public_growth_router.get("/account/promos/mine", summary="Personal promo codes owned by member")
def account_my_promos(request: HttpRequest):
    account = _require_member(request)
    rows = PromoCode.objects.filter(assigned_to_account=account).order_by("-created_at")[:50]
    return _json({"items": [_serialize_personal_promo(r) for r in rows]})


@public_growth_router.get("/account/referrals", summary="Member referral code, links and stats")
def account_referrals(request: HttpRequest):
    account = _require_member(request)
    ref = get_or_create_referral_code(account)
    cfg = get_referral_config()
    base = getattr(django_settings, "MEMBER_ACCOUNT_BASE_URL", "").rstrip("/")
    events = list(
        ReferralEvent.objects.filter(referrer=account)
        .select_related("referred__user")
        .order_by("-created_at")[:50]
    )
    return _json(
        {
            "code": ref.code,
            "isActive": ref.is_active and cfg.is_enabled,
            "links": {
                "fa": f"{base}/fa/account/register/?ref={ref.code}",
                "en": f"{base}/en/account/register/?ref={ref.code}",
            },
            "config": {
                "isEnabled": cfg.is_enabled,
                "referrerCredits": cfg.referrer_credits,
                "referredCredits": cfg.referred_credits,
                "referrerPoints": cfg.referrer_points,
                "referredPoints": cfg.referred_points,
            },
            "stats": {
                "signedUp": len(events),
                "rewarded": sum(1 for e in events if e.status == "rewarded"),
                "creditsEarned": sum(e.referrer_credits_granted for e in events),
                "pointsEarned": sum(e.referrer_points_granted for e in events),
            },
            "items": [
                {
                    "id": e.pk,
                    "referredDisplay": (
                        e.referred.display_name or _mask_email(e.referred.user.email)
                    ),
                    "status": e.status,
                    "creditsGranted": e.referrer_credits_granted,
                    "pointsGranted": e.referrer_points_granted,
                    "createdAt": e.created_at.isoformat(),
                    "rewardedAt": e.rewarded_at.isoformat() if e.rewarded_at else None,
                }
                for e in events
            ],
        }
    )


@public_growth_router.get(
    "/account/rewards",
    summary="Reward points wallet, rules, catalog & history",
)
def account_rewards(request: HttpRequest):
    account = _require_member(request)
    ensure_default_point_rules()
    wallet = get_or_create_point_wallet(account)
    catalog = list(RewardCatalogItem.objects.filter(is_active=True))
    rules = list(PointRule.objects.filter(is_active=True))
    ledger = list(RewardPointLedgerEntry.objects.filter(wallet=wallet)[:30])
    redemptions = list(
        RewardRedemption.objects.filter(account=account)
        .select_related("item", "issued_promo_code")
        .order_by("-created_at")[:30]
    )
    return _json(
        {
            "wallet": {
                "balance": int(wallet.balance_cached),
                "lifetimeEarned": int(wallet.lifetime_earned),
                "lifetimeSpent": int(wallet.lifetime_spent),
            },
            "rules": [
                {
                    "eventType": r.event_type,
                    "titleFa": r.title_fa,
                    "titleEn": r.title_en,
                    "pointsAwarded": r.points_awarded,
                    "dailyCapPoints": r.daily_cap_points,
                }
                for r in rules
            ],
            "catalog": [
                {
                    "slug": c.slug,
                    "titleFa": c.title_fa,
                    "titleEn": c.title_en,
                    "descriptionFa": c.description_fa,
                    "descriptionEn": c.description_en,
                    "pointsCost": c.points_cost,
                    "rewardKind": c.reward_kind,
                    "config": c.config,
                    "stockRemaining": (
                        max(0, c.stock_total - c.redeemed_count)
                        if c.stock_total is not None
                        else None
                    ),
                }
                for c in catalog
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
            "redemptions": [
                {
                    "id": r.pk,
                    "itemSlug": r.item.slug,
                    "titleFa": r.item.title_fa,
                    "titleEn": r.item.title_en,
                    "pointsSpent": r.points_spent,
                    "issuedCode": r.issued_promo_code.code if r.issued_promo_code else None,
                    "grantedCredits": r.granted_credits,
                    "grantedEntitlementId": r.granted_entitlement_id,
                    "createdAt": r.created_at.isoformat(),
                }
                for r in redemptions
            ],
        }
    )


@public_growth_router.post(
    "/account/rewards/{slug}/redeem",
    summary="Redeem a reward catalog item with verified points",
)
def account_reward_redeem(request: HttpRequest, slug: str):
    account = _require_member(request)
    _check_csrf(request)
    if not allow("reward_redeem", str(account.pk)):
        raise AdminError(429, "RATE_LIMITED", "Too many reward attempts.")
    try:
        red = redeem_reward_item(account, slug)
    except GrowthError as exc:
        raise AdminError(exc.status, exc.code, exc.message) from None
    wallet = get_or_create_point_wallet(account)
    return _json(
        {
            "redemption": {
                "id": red.pk,
                "itemSlug": red.item.slug,
                "pointsSpent": red.points_spent,
                "issuedCode": red.issued_promo_code.code if red.issued_promo_code else None,
                "grantedCredits": red.granted_credits,
                "grantedEntitlementId": red.granted_entitlement_id,
                "createdAt": red.created_at.isoformat(),
            },
            "wallet": {
                "balance": int(wallet.balance_cached),
                "lifetimeEarned": int(wallet.lifetime_earned),
                "lifetimeSpent": int(wallet.lifetime_spent),
            },
        }
    )
