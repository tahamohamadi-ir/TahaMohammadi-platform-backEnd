"""Atomic double-entry credit wallet, bucket drain & 2-phase metering (ADR-0013)."""

from __future__ import annotations

import datetime
import math
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from apps.credits.models import (
    CreditBucket,
    CreditLedgerEntry,
    CreditReservation,
    CreditValuation,
    CreditWallet,
    CurrencyCode,
    FeatureRateCard,
    LedgerEntryType,
    ReservationStatus,
    RoundingMode,
)
from apps.membership.models import Account

BUCKET_DRAIN_ORDER = (
    CreditBucket.PROMO,
    CreditBucket.MONTHLY,
    CreditBucket.PURCHASED,
)

_BUCKET_FIELD = {
    CreditBucket.PROMO: "balance_promo",
    CreditBucket.MONTHLY: "balance_monthly",
    CreditBucket.PURCHASED: "balance_purchased",
}


class CreditError(Exception):
    """Domain error with stable wire code and HTTP status."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def get_or_create_wallet(account: Account) -> CreditWallet:
    """Lazy wallet creation — safe when unverified registrations are discarded."""
    wallet, _ = CreditWallet.objects.get_or_create(account=account)
    return wallet


def _lock_wallet(account: Account) -> CreditWallet:
    get_or_create_wallet(account)
    return CreditWallet.objects.select_for_update().get(account=account)


def calculate_feature_cost(
    rate_card: FeatureRateCard, billable_units: Decimal | float | int
) -> int:
    """Compute integer credit cost for ``billable_units`` using rate-card rules."""
    units = Decimal(str(billable_units))
    if units <= 0:
        return 0
    raw_size = rate_card.unit_size
    unit_size = raw_size if raw_size and raw_size > 0 else Decimal("1")
    blocks = units / unit_size
    if rate_card.rounding_mode == RoundingMode.CEIL:
        billed_blocks = Decimal(math.ceil(blocks))
    elif rate_card.rounding_mode == RoundingMode.FLOOR:
        billed_blocks = Decimal(math.floor(blocks))
    else:
        billed_blocks = blocks
    unit_portion = int(
        (billed_blocks * Decimal(rate_card.unit_cost)).to_integral_value(rounding=ROUND_HALF_UP)
    )
    raw = int(rate_card.base_cost) + unit_portion
    return max(int(rate_card.min_cost), raw)


@transaction.atomic
def credit_wallet(
    account: Account,
    *,
    amount: int,
    entry_type: str,
    idempotency_key: str,
    bucket: str = CreditBucket.PROMO,
    expires_at: datetime.datetime | None = None,
    service_key: str = "core",
    feature_key: str = "",
    unit_type: str = "",
    units_consumed: Decimal | None = None,
    reference_type: str = "",
    reference_id: str = "",
    note: str = "",
    actor=None,
) -> CreditLedgerEntry:
    """Atomically credit one bucket and append an immutable ledger entry."""
    if amount <= 0:
        raise CreditError("VALIDATION", "Credit amount must be positive.", 400)
    if bucket not in _BUCKET_FIELD:
        raise CreditError("VALIDATION", "Unknown credit bucket.", 400)

    existing = CreditLedgerEntry.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        return existing

    wallet = _lock_wallet(account)
    field = _BUCKET_FIELD[bucket]
    setattr(wallet, field, getattr(wallet, field) + int(amount))
    wallet.lifetime_earned += int(amount)
    wallet.save(update_fields=[field, "lifetime_earned", "updated_at"])

    return CreditLedgerEntry.objects.create(
        wallet=wallet,
        idempotency_key=idempotency_key,
        entry_type=entry_type,
        bucket=bucket,
        delta=int(amount),
        balance_after=wallet.total_balance,
        expires_at=expires_at,
        service_key=service_key,
        feature_key=feature_key,
        unit_type=unit_type,
        units_consumed=units_consumed,
        reference_type=reference_type,
        reference_id=reference_id,
        note=note[:240],
        actor=actor,
    )


def _drain_buckets(
    wallet: CreditWallet,
    *,
    amount: int,
    entry_type: str,
    idempotency_key: str,
    service_key: str = "core",
    feature_key: str = "",
    unit_type: str = "",
    units_consumed: Decimal | None = None,
    reference_type: str = "",
    reference_id: str = "",
    note: str = "",
    actor=None,
) -> list[CreditLedgerEntry]:
    """Drain ``promo -> monthly -> purchased`` on an already-locked wallet."""
    remaining = int(amount)
    entries: list[CreditLedgerEntry] = []
    running_total = wallet.total_balance
    multi_parts: list[tuple[str, int]] = []

    for bucket in BUCKET_DRAIN_ORDER:
        if remaining <= 0:
            break
        field = _BUCKET_FIELD[bucket]
        held = int(getattr(wallet, field))
        if held <= 0:
            continue
        take = min(held, remaining)
        setattr(wallet, field, held - take)
        remaining -= take
        multi_parts.append((bucket, take))

    if remaining > 0:
        raise CreditError("INSUFFICIENT_CREDITS", "Not enough credits available.", 402)

    wallet.lifetime_spent += int(amount)
    wallet.save(
        update_fields=[
            "balance_promo",
            "balance_monthly",
            "balance_purchased",
            "lifetime_spent",
            "updated_at",
        ]
    )

    for idx, (bucket, take) in enumerate(multi_parts):
        running_total -= take
        key = idempotency_key if len(multi_parts) == 1 else f"{idempotency_key}::{bucket}"
        entries.append(
            CreditLedgerEntry.objects.create(
                wallet=wallet,
                idempotency_key=key,
                entry_type=entry_type,
                bucket=bucket,
                delta=-take,
                balance_after=running_total,
                service_key=service_key,
                feature_key=feature_key,
                unit_type=unit_type,
                units_consumed=units_consumed if idx == 0 else None,
                reference_type=reference_type,
                reference_id=reference_id,
                note=note[:240],
                actor=actor,
            )
        )
    return entries


@transaction.atomic
def debit_wallet(
    account: Account,
    *,
    amount: int,
    entry_type: str,
    idempotency_key: str,
    service_key: str = "core",
    feature_key: str = "",
    unit_type: str = "",
    units_consumed: Decimal | None = None,
    reference_type: str = "",
    reference_id: str = "",
    note: str = "",
    actor=None,
) -> list[CreditLedgerEntry]:
    """Atomically debit available credits in ``promo -> monthly -> purchased`` order."""
    if amount <= 0:
        raise CreditError("VALIDATION", "Debit amount must be positive.", 400)

    existing = list(
        CreditLedgerEntry.objects.filter(
            idempotency_key__in=[
                idempotency_key,
                f"{idempotency_key}::{CreditBucket.PROMO}",
                f"{idempotency_key}::{CreditBucket.MONTHLY}",
                f"{idempotency_key}::{CreditBucket.PURCHASED}",
            ]
        ).order_by("id")
    )
    if existing:
        return existing

    wallet = _lock_wallet(account)
    if wallet.available_balance < amount:
        raise CreditError("INSUFFICIENT_CREDITS", "Not enough credits available.", 402)

    return _drain_buckets(
        wallet,
        amount=amount,
        entry_type=entry_type,
        idempotency_key=idempotency_key,
        service_key=service_key,
        feature_key=feature_key,
        unit_type=unit_type,
        units_consumed=units_consumed,
        reference_type=reference_type,
        reference_id=reference_id,
        note=note,
        actor=actor,
    )


def _free_units_remaining(
    wallet: CreditWallet, rate_card: FeatureRateCard, now: datetime.datetime
) -> Decimal:
    """Remaining free units today/this month for one wallet & feature."""
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)

    daily_cap = Decimal(rate_card.free_daily_units or 0)
    monthly_cap = Decimal(rate_card.free_monthly_units or 0)
    if daily_cap <= 0 and monthly_cap <= 0:
        return Decimal("0")

    recent_res = CreditReservation.objects.filter(
        wallet=wallet,
        feature_key=rate_card.feature_key,
        status__in=(ReservationStatus.HELD, ReservationStatus.SETTLED),
        created_at__gte=month_start,
    )
    used_month = Decimal("0")
    used_day = Decimal("0")
    for res in recent_res:
        free_applied = Decimal(str((res.metadata or {}).get("freeUnitsApplied") or "0"))
        used_month += free_applied
        if res.created_at >= day_start:
            used_day += free_applied

    rem_candidates: list[Decimal] = []
    if daily_cap > 0:
        rem_candidates.append(max(Decimal("0"), daily_cap - used_day))
    if monthly_cap > 0:
        rem_candidates.append(max(Decimal("0"), monthly_cap - used_month))
    return min(rem_candidates) if rem_candidates else Decimal("0")


def _check_spend_caps(
    wallet: CreditWallet, rate_card: FeatureRateCard, prospective_cost: int, now: datetime.datetime
) -> None:
    if prospective_cost <= 0:
        return
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if rate_card.max_daily_credits_per_user is not None:
        spent = (
            CreditLedgerEntry.objects.filter(
                wallet=wallet,
                feature_key=rate_card.feature_key,
                entry_type=LedgerEntryType.CONSUME,
                created_at__gte=day_start,
            ).aggregate(total=Sum("delta"))["total"]
            or 0
        )
        held = (
            CreditReservation.objects.filter(
                wallet=wallet,
                feature_key=rate_card.feature_key,
                status=ReservationStatus.HELD,
                created_at__gte=day_start,
            ).aggregate(total=Sum("held_amount"))["total"]
            or 0
        )
        if abs(int(spent)) + int(held) + prospective_cost > rate_card.max_daily_credits_per_user:
            raise CreditError(
                "DAILY_SPEND_CAP_EXCEEDED",
                "Daily per-user spend cap reached for this feature.",
                429,
            )

    if rate_card.global_daily_credit_cap is not None:
        spent_all = (
            CreditLedgerEntry.objects.filter(
                feature_key=rate_card.feature_key,
                entry_type=LedgerEntryType.CONSUME,
                created_at__gte=day_start,
            ).aggregate(total=Sum("delta"))["total"]
            or 0
        )
        held_all = (
            CreditReservation.objects.filter(
                feature_key=rate_card.feature_key,
                status=ReservationStatus.HELD,
                created_at__gte=day_start,
            ).aggregate(total=Sum("held_amount"))["total"]
            or 0
        )
        total_all = abs(int(spent_all)) + int(held_all) + prospective_cost
        if total_all > rate_card.global_daily_credit_cap:
            raise CreditError(
                "DAILY_SPEND_CAP_EXCEEDED",
                "Global daily spend cap reached for this feature.",
                429,
            )


@transaction.atomic
def reserve_for_feature(
    account: Account,
    *,
    feature_key: str,
    estimated_units: Decimal | float | int,
    idempotency_key: str,
    ttl_seconds: int = 900,
    metadata: dict | None = None,
) -> CreditReservation:
    """Hold estimated credits (after free quota) before invoking an AI/GPU/service call."""
    existing = CreditReservation.objects.filter(idempotency_key=idempotency_key).first()
    if existing is not None:
        return existing

    rate_card = FeatureRateCard.objects.filter(feature_key=feature_key, is_active=True).first()
    if rate_card is None:
        raise CreditError("NOT_FOUND", f"No active rate card for {feature_key}.", 404)

    est_units = Decimal(str(estimated_units))
    if est_units < 0:
        raise CreditError("VALIDATION", "estimatedUnits must be >= 0.", 400)

    wallet = _lock_wallet(account)
    now = timezone.now()
    free_avail = _free_units_remaining(wallet, rate_card, now)
    free_applied = min(est_units, free_avail)
    billable_units = max(Decimal("0"), est_units - free_applied)
    held_amount = calculate_feature_cost(rate_card, billable_units)

    _check_spend_caps(wallet, rate_card, held_amount, now)
    if wallet.available_balance < held_amount:
        raise CreditError("INSUFFICIENT_CREDITS", "Not enough credits available.", 402)

    if held_amount > 0:
        wallet.reserved_cached += held_amount
        wallet.save(update_fields=["reserved_cached", "updated_at"])

    meta = dict(metadata or {})
    meta["freeUnitsApplied"] = str(free_applied)
    return CreditReservation.objects.create(
        wallet=wallet,
        idempotency_key=idempotency_key,
        service_key=rate_card.service_key,
        feature_key=rate_card.feature_key,
        status=ReservationStatus.HELD,
        held_amount=held_amount,
        estimated_units=est_units,
        expires_at=now + datetime.timedelta(seconds=max(30, int(ttl_seconds))),
        metadata=meta,
    )


@transaction.atomic
def settle_reservation(
    reservation_id,
    *,
    actual_units: Decimal | float | int,
    metadata: dict | None = None,
) -> CreditReservation:
    """Finalize a held reservation: charge actual cost and release unused hold."""
    res = CreditReservation.objects.select_for_update().filter(pk=reservation_id).first()
    if res is None:
        raise CreditError("RESERVATION_NOT_FOUND", "Reservation not found.", 404)
    if res.status == ReservationStatus.SETTLED:
        return res
    if res.status != ReservationStatus.HELD:
        raise CreditError(
            "RESERVATION_INVALID_STATE",
            f"Cannot settle reservation in state {res.status}.",
            409,
        )

    wallet = CreditWallet.objects.select_for_update().get(pk=res.wallet_id)
    rate_card = FeatureRateCard.objects.filter(feature_key=res.feature_key).first()
    if rate_card is None:
        raise CreditError("NOT_FOUND", f"Missing rate card for {res.feature_key}.", 404)

    act_units = Decimal(str(actual_units))
    if act_units < 0:
        raise CreditError("VALIDATION", "actualUnits must be >= 0.", 400)

    free_applied = min(act_units, Decimal(str((res.metadata or {}).get("freeUnitsApplied") or "0")))
    billable_units = max(Decimal("0"), act_units - free_applied)
    actual_cost = calculate_feature_cost(rate_card, billable_units)

    if wallet.available_balance + res.held_amount < actual_cost:
        raise CreditError("INSUFFICIENT_CREDITS", "Not enough credits to settle actual usage.", 402)

    wallet.reserved_cached = max(0, int(wallet.reserved_cached) - int(res.held_amount))
    wallet.save(update_fields=["reserved_cached", "updated_at"])

    if actual_cost > 0:
        _drain_buckets(
            wallet,
            amount=actual_cost,
            entry_type=LedgerEntryType.CONSUME,
            idempotency_key=f"settle:{res.pk}",
            service_key=res.service_key,
            feature_key=res.feature_key,
            unit_type=rate_card.unit_type,
            units_consumed=act_units,
            reference_type="credit_reservation",
            reference_id=str(res.pk),
            note=f"{rate_card.title_en}",
        )

    meta = dict(res.metadata or {})
    meta["freeUnitsApplied"] = str(free_applied)
    if metadata:
        meta.update(metadata)

    res.status = ReservationStatus.SETTLED
    res.settled_amount = actual_cost
    res.actual_units = act_units
    res.settled_at = timezone.now()
    res.metadata = meta
    res.save(
        update_fields=["status", "settled_amount", "actual_units", "settled_at", "metadata"]
    )
    return res


@transaction.atomic
def release_reservation(reservation_id, *, reason: str = "") -> CreditReservation:
    """Release a held reservation without charging the member."""
    res = CreditReservation.objects.select_for_update().filter(pk=reservation_id).first()
    if res is None:
        raise CreditError("RESERVATION_NOT_FOUND", "Reservation not found.", 404)
    if res.status == ReservationStatus.RELEASED:
        return res
    if res.status != ReservationStatus.HELD:
        raise CreditError(
            "RESERVATION_INVALID_STATE",
            f"Cannot release reservation in state {res.status}.",
            409,
        )

    wallet = CreditWallet.objects.select_for_update().get(pk=res.wallet_id)
    wallet.reserved_cached = max(0, int(wallet.reserved_cached) - int(res.held_amount))
    wallet.save(update_fields=["reserved_cached", "updated_at"])

    meta = dict(res.metadata or {})
    if reason:
        meta["releaseReason"] = reason[:240]
    res.status = ReservationStatus.RELEASED
    res.settled_amount = 0
    res.settled_at = timezone.now()
    res.metadata = meta
    res.save(update_fields=["status", "settled_amount", "settled_at", "metadata"])
    return res


def expire_stale_reservations() -> int:
    """Mark expired HELD reservations as EXPIRED and release wallet holds."""
    now = timezone.now()
    expired_ids = list(
        CreditReservation.objects.filter(
            status=ReservationStatus.HELD, expires_at__lte=now
        ).values_list("pk", flat=True)
    )
    count = 0
    for res_id in expired_ids:
        with transaction.atomic():
            res = CreditReservation.objects.select_for_update().filter(
                pk=res_id, status=ReservationStatus.HELD
            ).first()
            if res is None:
                continue
            wallet = CreditWallet.objects.select_for_update().get(pk=res.wallet_id)
            wallet.reserved_cached = max(0, int(wallet.reserved_cached) - int(res.held_amount))
            wallet.save(update_fields=["reserved_cached", "updated_at"])
            res.status = ReservationStatus.EXPIRED
            res.settled_amount = 0
            res.settled_at = now
            res.save(update_fields=["status", "settled_amount", "settled_at"])
            count += 1
    return count


def active_valuations() -> dict[str, dict]:
    """Latest active valuation per currency (IRT / USD)."""
    now = timezone.now()
    out: dict[str, dict] = {}
    for code in CurrencyCode.values:
        row = (
            CreditValuation.objects.filter(
                currency=code, is_active=True, effective_from__lte=now
            )
            .order_by("-effective_from", "-id")
            .first()
        )
        if row is not None:
            out[code] = {
                "currency": row.currency,
                "amountPerCredit": str(row.amount_per_credit),
                "effectiveFrom": row.effective_from.isoformat(),
            }
    return out
