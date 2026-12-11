"""Credit wallet, immutable ledger, two-phase reservations, valuations and rate cards (ADR-0013)."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models
from django.utils import timezone


class CreditBucket(models.TextChoices):
    PROMO = "promo", "Promo / Reward"
    MONTHLY = "monthly", "Monthly Allowance"
    PURCHASED = "purchased", "Purchased"


class LedgerEntryType(models.TextChoices):
    GRANT = "grant", "Admin grant"
    PURCHASE = "purchase", "Purchase"
    PROMO = "promo", "Promo / Voucher"
    REWARD_EXCHANGE = "reward_exchange", "Points exchange"
    REFERRAL_BONUS = "referral_bonus", "Referral bonus"
    CONSUME = "consume", "Feature / content consumption"
    REFUND = "refund", "Refund"
    EXPIRE = "expire", "Expiration"
    ADJUSTMENT = "adjustment", "Manual adjustment"


class ReservationStatus(models.TextChoices):
    HELD = "held", "Held"
    SETTLED = "settled", "Settled"
    RELEASED = "released", "Released"
    EXPIRED = "expired", "Expired"


class CurrencyCode(models.TextChoices):
    IRT = "IRT", "Iranian Toman"
    USD = "USD", "US Dollar"


class UnitType(models.TextChoices):
    REQUEST = "request", "Request"
    TOKEN_1K = "token_1k", "1K Tokens"
    AUDIO_SECOND = "audio_second", "Audio seconds"
    CHARACTER_1K = "character_1k", "1K Characters"
    MB = "mb", "Megabytes"
    SESSION = "session", "Session"
    SERVICE_MINUTE = "service_minute", "Service minutes"
    CUSTOM = "custom", "Custom unit"


class RoundingMode(models.TextChoices):
    CEIL = "ceil", "Ceil"
    EXACT = "exact", "Exact (half-up)"
    FLOOR = "floor", "Floor"


class CreditWallet(models.Model):
    """Per-account credit balance split across drain-ordered buckets."""

    account = models.OneToOneField(
        "membership.Account",
        on_delete=models.CASCADE,
        related_name="credit_wallet",
    )
    balance_promo = models.BigIntegerField(default=0)
    balance_monthly = models.BigIntegerField(default=0)
    balance_purchased = models.BigIntegerField(default=0)
    reserved_cached = models.BigIntegerField(default=0)
    lifetime_earned = models.BigIntegerField(default=0)
    lifetime_spent = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "credits_wallet"

    def __str__(self) -> str:
        return f"wallet:{self.account_id} avail={self.available_balance}"

    @property
    def total_balance(self) -> int:
        return int(self.balance_promo + self.balance_monthly + self.balance_purchased)

    @property
    def available_balance(self) -> int:
        return max(0, self.total_balance - int(self.reserved_cached))


class CreditLedgerEntry(models.Model):
    """Immutable append-only ledger entry for every credit balance movement."""

    wallet = models.ForeignKey(
        CreditWallet, on_delete=models.PROTECT, related_name="entries"
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    entry_type = models.CharField(max_length=24, choices=LedgerEntryType.choices)
    bucket = models.CharField(
        max_length=16, choices=CreditBucket.choices, default=CreditBucket.PROMO
    )
    delta = models.BigIntegerField()
    balance_after = models.BigIntegerField()
    expires_at = models.DateTimeField(null=True, blank=True)
    service_key = models.CharField(max_length=48, blank=True, db_index=True)
    feature_key = models.CharField(max_length=80, blank=True, db_index=True)
    unit_type = models.CharField(max_length=24, blank=True)
    units_consumed = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True
    )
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
        db_table = "credits_ledger_entry"
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["wallet", "-created_at"], name="cred_led_wal_cr_idx"),
            models.Index(fields=["feature_key", "-created_at"], name="cred_led_feat_cr_idx"),
        ]

    def __str__(self) -> str:
        return f"{self.wallet_id}:{self.entry_type}:{self.delta}"


class CreditReservation(models.Model):
    """Two-phase hold/settle/release reservation for metered AI/GPU/service calls."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    wallet = models.ForeignKey(
        CreditWallet, on_delete=models.PROTECT, related_name="reservations"
    )
    idempotency_key = models.CharField(max_length=128, unique=True)
    service_key = models.CharField(max_length=48, default="core")
    feature_key = models.CharField(max_length=80, db_index=True)
    status = models.CharField(
        max_length=16,
        choices=ReservationStatus.choices,
        default=ReservationStatus.HELD,
        db_index=True,
    )
    held_amount = models.BigIntegerField()
    settled_amount = models.BigIntegerField(null=True, blank=True)
    estimated_units = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    actual_units = models.DecimalField(
        max_digits=14, decimal_places=3, null=True, blank=True
    )
    expires_at = models.DateTimeField(db_index=True)
    settled_at = models.DateTimeField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "credits_reservation"
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"res:{self.pk}:{self.status}:{self.held_amount}"


class CreditValuation(models.Model):
    """Monetary value per 1 credit (e.g. 1000 IRT or 0.01 USD)."""

    currency = models.CharField(max_length=8, choices=CurrencyCode.choices, db_index=True)
    amount_per_credit = models.DecimalField(max_digits=14, decimal_places=4)
    effective_from = models.DateTimeField(default=timezone.now, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    note = models.CharField(max_length=240, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "credits_valuation"
        ordering = ["-effective_from", "-id"]

    def __str__(self) -> str:
        return f"1 credit = {self.amount_per_credit} {self.currency}"


class FeatureRateCard(models.Model):
    """Multi-unit, multi-service pricing rule for metered tools and services."""

    feature_key = models.CharField(max_length=80, unique=True)
    service_key = models.CharField(max_length=48, default="core", db_index=True)
    title_fa = models.CharField(max_length=120)
    title_en = models.CharField(max_length=120)
    unit_type = models.CharField(
        max_length=24, choices=UnitType.choices, default=UnitType.REQUEST
    )
    unit_size = models.DecimalField(max_digits=12, decimal_places=3, default=1)
    rounding_mode = models.CharField(
        max_length=12, choices=RoundingMode.choices, default=RoundingMode.CEIL
    )
    base_cost = models.PositiveIntegerField(default=0)
    unit_cost = models.PositiveIntegerField(default=1)
    min_cost = models.PositiveIntegerField(default=0)
    free_daily_units = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    free_monthly_units = models.DecimalField(max_digits=14, decimal_places=3, default=0)
    max_daily_credits_per_user = models.PositiveIntegerField(null=True, blank=True)
    global_daily_credit_cap = models.PositiveIntegerField(null=True, blank=True)
    provider_cost_per_unit_usd = models.DecimalField(
        max_digits=12, decimal_places=6, null=True, blank=True
    )
    is_active = models.BooleanField(default=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "credits_feature_rate_card"
        ordering = ["service_key", "feature_key"]

    def __str__(self) -> str:
        return f"{self.feature_key} ({self.service_key})"
