"""Promo codes, referrals, server-verified reward points and rewards catalog (ADR-0013)."""

from __future__ import annotations

from django.conf import settings
from django.db import models
from django.utils import timezone


class PromoKind(models.TextChoices):
    INVITE = "invite", "Invite code"
    CREDIT_VOUCHER = "credit_voucher", "Credit voucher"
    ENTITLEMENT_GRANT = "entitlement_grant", "Entitlement grant"
    DISCOUNT = "discount", "Discount code"


class DiscountType(models.TextChoices):
    PERCENT = "percent", "Percent"
    FIXED_IRT = "fixed_irt", "Fixed IRT"
    FIXED_USD_CENTS = "fixed_usd_cents", "Fixed USD cents"
    FIXED_CREDITS = "fixed_credits", "Fixed credits"


class ReferralStatus(models.TextChoices):
    SIGNED_UP = "signed_up", "Signed up (pending verification)"
    VERIFIED = "verified", "Email verified"
    REWARDED = "rewarded", "Rewarded"
    REJECTED = "rejected", "Rejected"


class PointEventType(models.TextChoices):
    LESSON_COMPLETED = "lesson_completed", "Lesson completed"
    COURSE_COMPLETED = "course_completed", "Course completed"
    REFERRAL_VERIFIED = "referral_verified", "Referral verified"
    STREAK_MILESTONE = "streak_milestone", "Streak milestone"
    ADMIN_GRANT = "admin_grant", "Admin grant"
    REWARD_REDEEM = "reward_redeem", "Reward redemption"
    ADJUSTMENT = "adjustment", "Manual adjustment"


class RewardKind(models.TextChoices):
    PERSONAL_DISCOUNT = "personal_discount", "Personal discount code"
    CREDIT_PACK = "credit_pack", "Credit pack"
    ENTITLEMENT_UNLOCK = "entitlement_unlock", "Entitlement / plan unlock"


class PromoCode(models.Model):
    """Unified invite, voucher, entitlement grant and discount code."""

    code = models.CharField(max_length=40, unique=True)
    kind = models.CharField(
        max_length=24, choices=PromoKind.choices, default=PromoKind.CREDIT_VOUCHER, db_index=True
    )
    title_fa = models.CharField(max_length=120, blank=True)
    title_en = models.CharField(max_length=120, blank=True)

    # Discount fields
    discount_type = models.CharField(
        max_length=24, choices=DiscountType.choices, blank=True
    )
    discount_value = models.PositiveBigIntegerField(null=True, blank=True)
    max_discount_amount = models.PositiveBigIntegerField(null=True, blank=True)
    min_order_amount = models.PositiveBigIntegerField(null=True, blank=True)
    applies_to_scope_type = models.CharField(max_length=24, blank=True, default="all")
    applies_to_scope_key = models.CharField(max_length=160, blank=True)
    first_purchase_only = models.BooleanField(default=False)

    # Credit voucher fields
    credit_amount = models.PositiveIntegerField(null=True, blank=True)
    credit_expires_days = models.PositiveIntegerField(null=True, blank=True)

    # Entitlement / invite fields
    grant_plan = models.ForeignKey(
        "access.Plan", on_delete=models.SET_NULL, null=True, blank=True, related_name="promo_codes"
    )
    grant_group = models.ForeignKey(
        "access.MemberGroup",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="promo_codes",
    )
    grant_scope_type = models.CharField(max_length=24, blank=True)
    grant_scope_key = models.CharField(max_length=160, blank=True)
    grant_duration_days = models.PositiveIntegerField(null=True, blank=True)
    grant_quota = models.PositiveIntegerField(null=True, blank=True)

    # Ownership & limits
    assigned_to_account = models.ForeignKey(
        "membership.Account",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="personal_promo_codes",
    )
    max_uses_total = models.PositiveIntegerField(null=True, blank=True)
    max_uses_per_account = models.PositiveIntegerField(default=1)
    used_count = models.PositiveIntegerField(default=0)
    starts_at = models.DateTimeField(default=timezone.now)
    expires_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "growth_promo_code"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"{self.code} ({self.kind})"

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)


class PromoRedemption(models.Model):
    """Audit row for each promo code usage."""

    promo_code = models.ForeignKey(
        PromoCode, on_delete=models.PROTECT, related_name="redemptions"
    )
    account = models.ForeignKey(
        "membership.Account", on_delete=models.CASCADE, related_name="promo_redemptions"
    )
    order_reference = models.CharField(max_length=128, blank=True)
    discount_applied = models.PositiveBigIntegerField(default=0)
    granted_credits = models.PositiveIntegerField(default=0)
    granted_entitlement_id = models.PositiveIntegerField(null=True, blank=True)
    redeemed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "growth_promo_redemption"
        ordering = ["-redeemed_at"]


class PendingSignupCode(models.Model):
    """Stores an optional invite code supplied at registration until email verification."""

    account = models.OneToOneField(
        "membership.Account", on_delete=models.CASCADE, related_name="pending_signup_code"
    )
    invite_code = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "growth_pending_signup_code"


class ReferralConfig(models.Model):
    """Singleton configuration for the member referral program."""

    is_enabled = models.BooleanField(default=True)
    referrer_credits = models.PositiveIntegerField(default=20)
    referred_credits = models.PositiveIntegerField(default=20)
    referrer_points = models.PositiveIntegerField(default=100)
    referred_points = models.PositiveIntegerField(default=50)
    credit_expires_days = models.PositiveIntegerField(null=True, blank=True, default=90)
    require_email_verified = models.BooleanField(default=True)
    max_rewarded_referrals_per_account = models.PositiveIntegerField(default=50)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "growth_referral_config"


class ReferralCode(models.Model):
    """One referral code per member account."""

    account = models.OneToOneField(
        "membership.Account", on_delete=models.CASCADE, related_name="referral_code"
    )
    code = models.CharField(max_length=32, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "growth_referral_code"

    def save(self, *args, **kwargs):
        self.code = self.code.strip().upper()
        super().save(*args, **kwargs)


class ReferralEvent(models.Model):
    """Tracks one invited member and whether rewards were granted or rejected."""

    referrer = models.ForeignKey(
        "membership.Account", on_delete=models.CASCADE, related_name="referrals_sent"
    )
    referred = models.OneToOneField(
        "membership.Account", on_delete=models.CASCADE, related_name="referral_received"
    )
    code_used = models.CharField(max_length=32)
    status = models.CharField(
        max_length=16, choices=ReferralStatus.choices, default=ReferralStatus.SIGNED_UP
    )
    referrer_credits_granted = models.PositiveIntegerField(default=0)
    referred_credits_granted = models.PositiveIntegerField(default=0)
    referrer_points_granted = models.PositiveIntegerField(default=0)
    referred_points_granted = models.PositiveIntegerField(default=0)
    rejection_reason = models.CharField(max_length=160, blank=True)
    rewarded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "growth_referral_event"
        ordering = ["-created_at"]


class RewardPointWallet(models.Model):
    """Server-verified spendable gamification points wallet."""

    account = models.OneToOneField(
        "membership.Account", on_delete=models.CASCADE, related_name="point_wallet"
    )
    balance_cached = models.BigIntegerField(default=0)
    lifetime_earned = models.BigIntegerField(default=0)
    lifetime_spent = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "growth_point_wallet"


class RewardPointLedgerEntry(models.Model):
    """Immutable append-only ledger for server-verified reward points."""

    wallet = models.ForeignKey(
        RewardPointWallet, on_delete=models.PROTECT, related_name="entries"
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    event_type = models.CharField(max_length=32, choices=PointEventType.choices)
    delta = models.BigIntegerField()
    balance_after = models.BigIntegerField()
    reference_type = models.CharField(max_length=48, blank=True)
    reference_id = models.CharField(max_length=128, blank=True)
    note = models.CharField(max_length=240, blank=True)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = "growth_point_ledger_entry"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["wallet", "-created_at"], name="grow_pt_wal_cr_idx"),
        ]


class PointRule(models.Model):
    """Admin-configurable server point award rules per verified event."""

    event_type = models.CharField(max_length=32, unique=True)
    title_fa = models.CharField(max_length=120)
    title_en = models.CharField(max_length=120)
    points_awarded = models.PositiveIntegerField(default=10)
    daily_cap_points = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "growth_point_rule"
        ordering = ["event_type"]


class RewardCatalogItem(models.Model):
    """Items members can redeem using their verified reward points."""

    slug = models.SlugField(max_length=64, unique=True)
    title_fa = models.CharField(max_length=120)
    title_en = models.CharField(max_length=120)
    description_fa = models.TextField(blank=True)
    description_en = models.TextField(blank=True)
    points_cost = models.PositiveIntegerField()
    reward_kind = models.CharField(max_length=24, choices=RewardKind.choices)
    config = models.JSONField(default=dict, blank=True)
    max_redemptions_per_account = models.PositiveIntegerField(null=True, blank=True)
    stock_total = models.PositiveIntegerField(null=True, blank=True)
    redeemed_count = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "growth_reward_catalog"
        ordering = ["sort_order", "points_cost", "slug"]


class RewardRedemption(models.Model):
    """History of reward redemptions by members."""

    item = models.ForeignKey(
        RewardCatalogItem, on_delete=models.PROTECT, related_name="redemptions"
    )
    account = models.ForeignKey(
        "membership.Account", on_delete=models.CASCADE, related_name="reward_redemptions"
    )
    points_spent = models.PositiveIntegerField()
    issued_promo_code = models.ForeignKey(
        PromoCode, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    granted_credits = models.PositiveIntegerField(default=0)
    granted_entitlement_id = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "growth_reward_redemption"
        ordering = ["-created_at"]
