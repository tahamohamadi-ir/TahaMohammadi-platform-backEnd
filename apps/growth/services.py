"""Services for promo codes, referrals, server-verified points and reward redemptions."""

from __future__ import annotations

import datetime
import secrets

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.access.evaluator import grant_entitlement
from apps.access.models import EntitlementSource, MemberGroupMembership, Plan
from apps.credits.models import CreditBucket, LedgerEntryType
from apps.credits.services import credit_wallet
from apps.growth.models import (
    DiscountType,
    PendingSignupCode,
    PointEventType,
    PointRule,
    PromoCode,
    PromoKind,
    PromoRedemption,
    ReferralCode,
    ReferralConfig,
    ReferralEvent,
    ReferralStatus,
    RewardCatalogItem,
    RewardKind,
    RewardPointLedgerEntry,
    RewardPointWallet,
    RewardRedemption,
)
from apps.membership.models import Account

_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"

DEFAULT_POINT_RULES = (
    {
        "event_type": PointEventType.LESSON_COMPLETED,
        "title_fa": "تکمیل هر درس",
        "title_en": "Complete a lesson",
        "points_awarded": 10,
        "daily_cap_points": 100,
    },
    {
        "event_type": PointEventType.COURSE_COMPLETED,
        "title_fa": "تکمیل کامل یک دوره",
        "title_en": "Complete a course",
        "points_awarded": 150,
        "daily_cap_points": None,
    },
    {
        "event_type": PointEventType.REFERRAL_VERIFIED,
        "title_fa": "تأیید دعوت از دوست",
        "title_en": "Verified friend referral",
        "points_awarded": 100,
        "daily_cap_points": 500,
    },
)


class GrowthError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def normalize_code(raw: str) -> str:
    return (raw or "").strip().upper()


def generate_random_code(prefix: str = "", length: int = 8) -> str:
    body = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(length))
    return f"{prefix}{body}".upper()


def get_referral_config() -> ReferralConfig:
    row, _ = ReferralConfig.objects.get_or_create(pk=1)
    return row


def ensure_default_point_rules() -> None:
    for spec in DEFAULT_POINT_RULES:
        PointRule.objects.get_or_create(
            event_type=spec["event_type"],
            defaults={
                "title_fa": spec["title_fa"],
                "title_en": spec["title_en"],
                "points_awarded": spec["points_awarded"],
                "daily_cap_points": spec["daily_cap_points"],
                "is_active": True,
            },
        )


def get_or_create_referral_code(account: Account) -> ReferralCode:
    existing = ReferralCode.objects.filter(account=account).first()
    if existing is not None:
        return existing
    for _ in range(8):
        candidate = f"TM-{''.join(secrets.choice(_CODE_ALPHABET) for _ in range(6))}"
        if not ReferralCode.objects.filter(code=candidate).exists():
            return ReferralCode.objects.create(account=account, code=candidate)
    return ReferralCode.objects.create(
        account=account, code=f"TM-{account.pk}{secrets.token_hex(2).upper()}"
    )


def get_or_create_point_wallet(account: Account) -> RewardPointWallet:
    wallet, _ = RewardPointWallet.objects.get_or_create(account=account)
    return wallet


def _lock_point_wallet(account: Account) -> RewardPointWallet:
    get_or_create_point_wallet(account)
    return RewardPointWallet.objects.select_for_update().get(account=account)


@transaction.atomic
def adjust_points(
    account: Account,
    *,
    delta: int,
    event_type: str,
    idempotency_key: str,
    reference_type: str = "",
    reference_id: str = "",
    note: str = "",
    actor=None,
) -> RewardPointLedgerEntry:
    """Atomically credit or debit spendable reward points."""
    existing = RewardPointLedgerEntry.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        return existing
    if delta == 0:
        raise GrowthError("VALIDATION", "Point delta cannot be zero.", 400)

    wallet = _lock_point_wallet(account)
    if delta < 0 and wallet.balance_cached < abs(delta):
        raise GrowthError("INSUFFICIENT_POINTS", "Not enough reward points.", 409)

    wallet.balance_cached += delta
    if delta > 0:
        wallet.lifetime_earned += delta
    else:
        wallet.lifetime_spent += abs(delta)
    wallet.save(
        update_fields=["balance_cached", "lifetime_earned", "lifetime_spent", "updated_at"]
    )

    return RewardPointLedgerEntry.objects.create(
        wallet=wallet,
        idempotency_key=idempotency_key,
        event_type=event_type,
        delta=delta,
        balance_after=wallet.balance_cached,
        reference_type=reference_type,
        reference_id=reference_id,
        note=note[:240],
        actor=actor,
    )


@transaction.atomic
def award_points_for_event(
    account: Account,
    *,
    event_type: str,
    idempotency_key: str,
    reference_type: str = "",
    reference_id: str = "",
    note: str = "",
) -> RewardPointLedgerEntry | None:
    """Award server-verified points according to the active PointRule & daily cap."""
    ensure_default_point_rules()
    if RewardPointLedgerEntry.objects.filter(idempotency_key=idempotency_key).exists():
        return None
    rule = PointRule.objects.filter(event_type=event_type, is_active=True).first()
    if rule is None or rule.points_awarded <= 0:
        return None

    wallet = _lock_point_wallet(account)
    points = int(rule.points_awarded)

    if rule.daily_cap_points is not None:
        day_start = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)
        earned_today = (
            RewardPointLedgerEntry.objects.filter(
                wallet=wallet,
                event_type=event_type,
                delta__gt=0,
                created_at__gte=day_start,
            ).aggregate(total=Sum("delta"))["total"]
            or 0
        )
        remaining_cap = max(0, int(rule.daily_cap_points) - int(earned_today))
        points = min(points, remaining_cap)
        if points <= 0:
            return None

    wallet.balance_cached += points
    wallet.lifetime_earned += points
    wallet.save(update_fields=["balance_cached", "lifetime_earned", "updated_at"])

    return RewardPointLedgerEntry.objects.create(
        wallet=wallet,
        idempotency_key=idempotency_key,
        event_type=event_type,
        delta=points,
        balance_after=wallet.balance_cached,
        reference_type=reference_type,
        reference_id=reference_id,
        note=note[:240] or rule.title_en,
    )


# ---------------------------------------------------------------------------
# Promo code validation & redemption
# ---------------------------------------------------------------------------


def _validate_promo_row(
    promo: PromoCode | None,
    account: Account,
    *,
    allowed_kinds: tuple[str, ...],
) -> PromoCode:
    if promo is None or not promo.is_active:
        raise GrowthError("PROMO_INVALID", "This code is invalid or inactive.", 400)
    if promo.kind not in allowed_kinds:
        raise GrowthError("PROMO_NOT_APPLICABLE", "This code cannot be used here.", 422)

    now = timezone.now()
    if promo.starts_at and promo.starts_at > now:
        raise GrowthError("PROMO_INVALID", "This code is not active yet.", 400)
    if promo.expires_at and promo.expires_at <= now:
        raise GrowthError("PROMO_EXPIRED", "This code has expired.", 400)

    if promo.assigned_to_account_id is not None and promo.assigned_to_account_id != account.pk:
        raise GrowthError(
            "PROMO_NOT_APPLICABLE",
            "This personal code belongs to another account.",
            422,
        )

    if promo.max_uses_total is not None and promo.used_count >= promo.max_uses_total:
        raise GrowthError("PROMO_EXHAUSTED", "This code has reached its total usage limit.", 409)

    per_user_used = PromoRedemption.objects.filter(promo_code=promo, account=account).count()
    if per_user_used >= promo.max_uses_per_account:
        raise GrowthError("PROMO_ALREADY_USED", "You have already used this code.", 409)

    return promo


def validate_discount_code(
    account: Account,
    raw_code: str,
    *,
    scope_type: str = "all",
    scope_key: str = "",
    order_amount: int = 0,
) -> dict:
    """Preview a discount code without consuming it."""
    code = normalize_code(raw_code)
    promo = PromoCode.objects.filter(code=code).first()
    promo = _validate_promo_row(promo, account, allowed_kinds=(PromoKind.DISCOUNT,))

    if promo.applies_to_scope_type and promo.applies_to_scope_type != "all":
        if promo.applies_to_scope_type != scope_type:
            raise GrowthError("PROMO_NOT_APPLICABLE", "Code does not apply to this item.", 422)
        if promo.applies_to_scope_key and promo.applies_to_scope_key != scope_key:
            raise GrowthError("PROMO_NOT_APPLICABLE", "Code does not apply to this item.", 422)

    if promo.min_order_amount and order_amount < promo.min_order_amount:
        raise GrowthError("PROMO_NOT_APPLICABLE", "Order amount is below minimum.", 422)

    val = int(promo.discount_value or 0)
    if promo.discount_type == DiscountType.PERCENT:
        discount = (order_amount * min(100, val)) // 100
        if promo.max_discount_amount:
            discount = min(discount, int(promo.max_discount_amount))
    else:
        discount = min(order_amount, val) if order_amount > 0 else val

    return {
        "valid": True,
        "code": promo.code,
        "discountType": promo.discount_type,
        "discountValue": val,
        "discountAmount": discount,
        "finalAmount": max(0, order_amount - discount),
    }


@transaction.atomic
def redeem_promo_code(account: Account, raw_code: str) -> PromoRedemption:
    """Redeem a credit_voucher, entitlement_grant, or invite code atomically."""
    code = normalize_code(raw_code)
    promo = (
        PromoCode.objects.select_for_update()
        .select_related("grant_plan", "grant_group")
        .filter(code=code)
        .first()
    )
    promo = _validate_promo_row(
        promo,
        account,
        allowed_kinds=(
            PromoKind.CREDIT_VOUCHER,
            PromoKind.ENTITLEMENT_GRANT,
            PromoKind.INVITE,
        ),
    )

    granted_credits = 0
    granted_entitlement_id: int | None = None

    if promo.credit_amount and promo.credit_amount > 0:
        expires_at = None
        if promo.credit_expires_days:
            expires_at = timezone.now() + datetime.timedelta(days=int(promo.credit_expires_days))
        credit_wallet(
            account,
            amount=int(promo.credit_amount),
            entry_type=LedgerEntryType.PROMO,
            idempotency_key=f"promo:{promo.pk}:{account.pk}:{promo.used_count}",
            bucket=CreditBucket.PROMO,
            expires_at=expires_at,
            reference_type="promo_code",
            reference_id=promo.code,
            note=promo.title_en or f"Promo {promo.code}",
        )
        granted_credits = int(promo.credit_amount)

    if promo.grant_group is not None:
        MemberGroupMembership.objects.get_or_create(group=promo.grant_group, account=account)

    if promo.grant_plan is not None:
        ent = grant_entitlement(
            account=account,
            plan=promo.grant_plan,
            scope_type="plan",
            scope_key=promo.grant_plan.slug,
            source=EntitlementSource.VOUCHER,
            quota_total=promo.grant_quota,
            duration_days=promo.grant_duration_days,
            reason=f"Promo {promo.code}",
        )
        granted_entitlement_id = ent.pk
    elif promo.grant_scope_type and promo.grant_scope_key:
        ent = grant_entitlement(
            account=account,
            scope_type=promo.grant_scope_type,
            scope_key=promo.grant_scope_key,
            source=EntitlementSource.VOUCHER,
            quota_total=promo.grant_quota,
            duration_days=promo.grant_duration_days,
            reason=f"Promo {promo.code}",
        )
        granted_entitlement_id = ent.pk

    promo.used_count += 1
    promo.save(update_fields=["used_count", "updated_at"])

    return PromoRedemption.objects.create(
        promo_code=promo,
        account=account,
        granted_credits=granted_credits,
        granted_entitlement_id=granted_entitlement_id,
    )


# ---------------------------------------------------------------------------
# Referrals & registration hooks
# ---------------------------------------------------------------------------


def validate_signup_codes(*, referral_code: str = "", invite_code: str = "") -> None:
    """Validate optional codes before account creation so errors never leak email status."""
    ref = normalize_code(referral_code)
    inv = normalize_code(invite_code)
    if ref:
        cfg = get_referral_config()
        if not cfg.is_enabled:
            raise GrowthError("PROMO_INVALID", "Referrals are currently disabled.", 400)
        if not ReferralCode.objects.filter(code=ref, is_active=True).exists():
            raise GrowthError("PROMO_INVALID", "Referral code is not valid.", 400)
    if inv:
        promo = PromoCode.objects.filter(code=inv, is_active=True, kind=PromoKind.INVITE).first()
        now = timezone.now()
        if promo is None or (promo.expires_at and promo.expires_at <= now):
            raise GrowthError("PROMO_INVALID", "Invite code is invalid or expired.", 400)
        if promo.max_uses_total is not None and promo.used_count >= promo.max_uses_total:
            raise GrowthError("PROMO_EXHAUSTED", "Invite code has reached its limit.", 409)


def record_signup_codes(
    account: Account, *, referral_code: str = "", invite_code: str = ""
) -> None:
    """Persist pending referral/invite linkage (rewards wait until email verification)."""
    ref = normalize_code(referral_code)
    inv = normalize_code(invite_code)

    if ref:
        ref_row = (
            ReferralCode.objects.filter(code=ref, is_active=True)
            .select_related("account")
            .first()
        )
        if ref_row is not None:
            if ref_row.account_id == account.pk:
                raise GrowthError("SELF_REFERRAL_FORBIDDEN", "You cannot refer yourself.", 422)
            ReferralEvent.objects.get_or_create(
                referred=account,
                defaults={
                    "referrer": ref_row.account,
                    "code_used": ref,
                    "status": ReferralStatus.SIGNED_UP,
                },
            )
    if inv:
        PendingSignupCode.objects.update_or_create(
            account=account, defaults={"invite_code": inv}
        )


@transaction.atomic
def process_account_verified_growth(account: Account) -> None:
    """Ensure referral code exists and settle any pending referral/invite rewards."""
    get_or_create_referral_code(account)

    # Apply pending invite code if present
    pending = PendingSignupCode.objects.filter(account=account).first()
    if pending is not None:
        try:
            redeem_promo_code(account, pending.invite_code)
        except GrowthError:
            pass
        pending.delete()

    # Settle referral rewards once
    event = (
        ReferralEvent.objects.select_for_update()
        .filter(referred=account, status=ReferralStatus.SIGNED_UP)
        .select_related("referrer")
        .first()
    )
    if event is None:
        return

    cfg = get_referral_config()
    if not cfg.is_enabled:
        event.status = ReferralStatus.VERIFIED
        event.save(update_fields=["status"])
        return

    if event.referrer_id == account.pk:
        event.status = ReferralStatus.REJECTED
        event.rejection_reason = "Self referral"
        event.save(update_fields=["status", "rejection_reason"])
        return

    rewarded_count = ReferralEvent.objects.filter(
        referrer=event.referrer, status=ReferralStatus.REWARDED
    ).count()
    if rewarded_count >= cfg.max_rewarded_referrals_per_account:
        event.status = ReferralStatus.VERIFIED
        event.rejection_reason = "Referrer cap reached"
        event.save(update_fields=["status", "rejection_reason"])
        return

    expires_at = None
    if cfg.credit_expires_days:
        expires_at = timezone.now() + datetime.timedelta(days=int(cfg.credit_expires_days))

    if cfg.referrer_credits > 0:
        credit_wallet(
            event.referrer,
            amount=cfg.referrer_credits,
            entry_type=LedgerEntryType.REFERRAL_BONUS,
            idempotency_key=f"ref:referrer:{event.pk}",
            bucket=CreditBucket.PROMO,
            expires_at=expires_at,
            reference_type="referral_event",
            reference_id=str(event.pk),
            note=f"Referral reward ({event.code_used})",
        )
    if cfg.referred_credits > 0:
        credit_wallet(
            account,
            amount=cfg.referred_credits,
            entry_type=LedgerEntryType.REFERRAL_BONUS,
            idempotency_key=f"ref:referred:{event.pk}",
            bucket=CreditBucket.PROMO,
            expires_at=expires_at,
            reference_type="referral_event",
            reference_id=str(event.pk),
            note=f"Welcome referral bonus ({event.code_used})",
        )
    if cfg.referrer_points > 0:
        adjust_points(
            event.referrer,
            delta=cfg.referrer_points,
            event_type=PointEventType.REFERRAL_VERIFIED,
            idempotency_key=f"refpt:referrer:{event.pk}",
            reference_type="referral_event",
            reference_id=str(event.pk),
            note="Friend joined & verified",
        )
    if cfg.referred_points > 0:
        adjust_points(
            account,
            delta=cfg.referred_points,
            event_type=PointEventType.REFERRAL_VERIFIED,
            idempotency_key=f"refpt:referred:{event.pk}",
            reference_type="referral_event",
            reference_id=str(event.pk),
            note="Joined via referral",
        )

    event.status = ReferralStatus.REWARDED
    event.referrer_credits_granted = cfg.referrer_credits
    event.referred_credits_granted = cfg.referred_credits
    event.referrer_points_granted = cfg.referrer_points
    event.referred_points_granted = cfg.referred_points
    event.rewarded_at = timezone.now()
    event.save(
        update_fields=[
            "status",
            "referrer_credits_granted",
            "referred_credits_granted",
            "referrer_points_granted",
            "referred_points_granted",
            "rewarded_at",
        ]
    )


# ---------------------------------------------------------------------------
# Reward catalog redemptions
# ---------------------------------------------------------------------------


@transaction.atomic
def redeem_reward_item(account: Account, slug: str) -> RewardRedemption:
    """Spend verified points to mint a personal discount, credit pack or entitlement."""
    item = RewardCatalogItem.objects.select_for_update().filter(slug=slug, is_active=True).first()
    if item is None:
        raise GrowthError("NOT_FOUND", "Reward item not found.", 404)

    if item.stock_total is not None and item.redeemed_count >= item.stock_total:
        raise GrowthError("REWARD_OUT_OF_STOCK", "This reward is out of stock.", 409)

    if item.max_redemptions_per_account is not None:
        used = RewardRedemption.objects.filter(item=item, account=account).count()
        if used >= item.max_redemptions_per_account:
            raise GrowthError(
                "REWARD_LIMIT_REACHED", "You have reached the limit for this reward.", 409
            )

    redeem_seq = item.redeemed_count + 1
    adjust_points(
        account,
        delta=-int(item.points_cost),
        event_type=PointEventType.REWARD_REDEEM,
        idempotency_key=f"reward:{item.pk}:{account.pk}:{redeem_seq}:{secrets.token_hex(4)}",
        reference_type="reward_catalog",
        reference_id=item.slug,
        note=item.title_en,
    )

    cfg = item.config if isinstance(item.config, dict) else {}
    issued_promo: PromoCode | None = None
    granted_credits = 0
    granted_entitlement_id: int | None = None

    if item.reward_kind == RewardKind.PERSONAL_DISCOUNT:
        expires_days = int(cfg.get("expires_days") or cfg.get("expiresDays") or 30)
        code = generate_random_code(prefix="RW-", length=8)
        while PromoCode.objects.filter(code=code).exists():
            code = generate_random_code(prefix="RW-", length=8)
        issued_promo = PromoCode.objects.create(
            code=code,
            kind=PromoKind.DISCOUNT,
            title_fa=item.title_fa,
            title_en=item.title_en,
            discount_type=str(
                cfg.get("discount_type") or cfg.get("discountType") or DiscountType.PERCENT
            ),
            discount_value=int(cfg.get("discount_value") or cfg.get("discountValue") or 10),
            max_discount_amount=cfg.get("max_discount_amount") or cfg.get("maxDiscountAmount"),
            applies_to_scope_type=str(
                cfg.get("applies_to_scope_type") or cfg.get("appliesToScopeType") or "all"
            ),
            applies_to_scope_key=str(
                cfg.get("applies_to_scope_key") or cfg.get("appliesToScopeKey") or ""
            ),
            assigned_to_account=account,
            max_uses_total=1,
            max_uses_per_account=1,
            expires_at=timezone.now() + datetime.timedelta(days=expires_days),
        )
    elif item.reward_kind == RewardKind.CREDIT_PACK:
        amount = int(cfg.get("credit_amount") or cfg.get("creditAmount") or 10)
        exp_days = cfg.get("credit_expires_days") or cfg.get("creditExpiresDays")
        exp = timezone.now() + datetime.timedelta(days=int(exp_days)) if exp_days else None
        credit_wallet(
            account,
            amount=amount,
            entry_type=LedgerEntryType.REWARD_EXCHANGE,
            idempotency_key=f"reward_cred:{item.pk}:{account.pk}:{redeem_seq}:{secrets.token_hex(4)}",
            bucket=CreditBucket.PROMO,
            expires_at=exp,
            reference_type="reward_catalog",
            reference_id=item.slug,
            note=item.title_en,
        )
        granted_credits = amount
    elif item.reward_kind == RewardKind.ENTITLEMENT_UNLOCK:
        plan_slug = str(cfg.get("plan_slug") or cfg.get("planSlug") or "").strip()
        duration_days = cfg.get("duration_days") or cfg.get("durationDays") or 7
        plan = Plan.objects.filter(slug=plan_slug).first() if plan_slug else None
        if plan is not None:
            ent = grant_entitlement(
                account=account,
                plan=plan,
                scope_type="plan",
                scope_key=plan.slug,
                source=EntitlementSource.REWARD,
                duration_days=int(duration_days),
                reason=f"Reward {item.slug}",
            )
            granted_entitlement_id = ent.pk
        else:
            scope_type = str(cfg.get("scope_type") or cfg.get("scopeType") or "course")
            scope_key = str(cfg.get("scope_key") or cfg.get("scopeKey") or "*")
            ent = grant_entitlement(
                account=account,
                scope_type=scope_type,
                scope_key=scope_key,
                source=EntitlementSource.REWARD,
                duration_days=int(duration_days),
                reason=f"Reward {item.slug}",
            )
            granted_entitlement_id = ent.pk

    item.redeemed_count += 1
    item.save(update_fields=["redeemed_count", "updated_at"])

    return RewardRedemption.objects.create(
        item=item,
        account=account,
        points_spent=int(item.points_cost),
        issued_promo_code=issued_promo,
        granted_credits=granted_credits,
        granted_entitlement_id=granted_entitlement_id,
    )
