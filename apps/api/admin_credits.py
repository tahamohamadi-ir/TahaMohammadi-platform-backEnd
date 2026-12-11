"""Admin credit management, valuations, rate cards and global ledger (ADR-0013)."""

from __future__ import annotations

import datetime
import json
import uuid
from decimal import Decimal, InvalidOperation

from django.db.models import Q
from django.utils import timezone
from ninja import Router

from apps.api.admin_common import (
    NOT_FOUND,
    VALIDATION,
    AdminError,
    _audit_log,
    _check_csrf,
    _parse_positive_int,
    _require_admin_otp,
)
from apps.api.public_credits import serialize_ledger_entry, serialize_wallet
from apps.credits.models import (
    CreditBucket,
    CreditLedgerEntry,
    CreditValuation,
    CurrencyCode,
    FeatureRateCard,
    LedgerEntryType,
    RoundingMode,
    UnitType,
)
from apps.credits.services import (
    CreditError,
    active_valuations,
    credit_wallet,
    debit_wallet,
    get_or_create_wallet,
)
from apps.membership.models import Account

admin_credits_router = Router(tags=["credits"])
MAX_PAGE_SIZE = 100


def _json_body(request) -> dict:
    try:
        parsed = json.loads(request.body or b"{}")
    except ValueError:
        raise AdminError(400, VALIDATION, "Invalid JSON body.") from None
    if not isinstance(parsed, dict):
        raise AdminError(400, VALIDATION, "A JSON object is required.")
    return parsed


def _parse_decimal(raw: object, field_name: str, *, default: Decimal | None = None) -> Decimal:
    if raw in (None, ""):
        if default is not None:
            return default
        raise AdminError(400, VALIDATION, f"{field_name} is required.")
    try:
        return Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise AdminError(
            400, VALIDATION, f"Invalid decimal for {field_name}.", {field_name: ["invalid"]}
        ) from None


def _rate_card_out(row: FeatureRateCard) -> dict:
    return {
        "id": row.pk,
        "featureKey": row.feature_key,
        "serviceKey": row.service_key,
        "titleFa": row.title_fa,
        "titleEn": row.title_en,
        "unitType": row.unit_type,
        "unitSize": str(row.unit_size),
        "roundingMode": row.rounding_mode,
        "baseCost": row.base_cost,
        "unitCost": row.unit_cost,
        "minCost": row.min_cost,
        "freeDailyUnits": str(row.free_daily_units),
        "freeMonthlyUnits": str(row.free_monthly_units),
        "maxDailyCreditsPerUser": row.max_daily_credits_per_user,
        "globalDailyCreditCap": row.global_daily_credit_cap,
        "providerCostPerUnitUsd": (
            str(row.provider_cost_per_unit_usd)
            if row.provider_cost_per_unit_usd is not None
            else None
        ),
        "isActive": row.is_active,
        "updatedAt": row.updated_at.isoformat(),
    }


def _valuation_out(row: CreditValuation) -> dict:
    return {
        "id": row.pk,
        "currency": row.currency,
        "amountPerCredit": str(row.amount_per_credit),
        "effectiveFrom": row.effective_from.isoformat(),
        "isActive": row.is_active,
        "note": row.note,
        "createdAt": row.created_at.isoformat(),
    }


@admin_credits_router.get(
    "/members/{int:member_id}/wallet",
    summary="Member wallet summary and recent credit ledger",
)
def admin_member_wallet(request, member_id: int):
    _require_admin_otp(request)
    account = Account.objects.filter(pk=member_id).first()
    if account is None:
        raise AdminError(404, NOT_FOUND, "No such member.")
    wallet = get_or_create_wallet(account)
    entries = list(CreditLedgerEntry.objects.filter(wallet=wallet)[:50])
    return {
        "wallet": serialize_wallet(wallet),
        "valuations": active_valuations(),
        "entries": [serialize_ledger_entry(e) for e in entries],
    }


@admin_credits_router.post(
    "/members/{int:member_id}/credits/adjust",
    summary="Manually credit or debit a member wallet",
)
def admin_adjust_member_credits(request, member_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    account = Account.objects.filter(pk=member_id).first()
    if account is None:
        raise AdminError(404, NOT_FOUND, "No such member.")
    payload = _json_body(request)
    try:
        delta = int(payload.get("delta"))
    except (TypeError, ValueError):
        raise AdminError(
            400, VALIDATION, "Integer delta is required.", {"delta": ["invalid"]}
        ) from None
    if delta == 0:
        raise AdminError(400, VALIDATION, "delta cannot be 0.", {"delta": ["invalid"]})
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise AdminError(400, VALIDATION, "reason is required.", {"reason": ["required"]})

    bucket = str(payload.get("bucket") or CreditBucket.PROMO)
    expires_days = payload.get("expiresDays")
    expires_at = None
    if expires_days is not None and expires_days != "":
        try:
            days = int(expires_days)
            if days < 1:
                raise ValueError
            expires_at = timezone.now() + datetime.timedelta(days=days)
        except (TypeError, ValueError):
            raise AdminError(400, VALIDATION, "expiresDays must be >= 1.") from None

    idem_key = str(payload.get("idempotencyKey") or f"admin:{request.user.pk}:{uuid.uuid4()}")
    try:
        if delta > 0:
            credit_wallet(
                account,
                amount=delta,
                entry_type=LedgerEntryType.GRANT,
                idempotency_key=idem_key,
                bucket=bucket,
                expires_at=expires_at,
                note=reason,
                actor=request.user,
            )
        else:
            debit_wallet(
                account,
                amount=abs(delta),
                entry_type=LedgerEntryType.ADJUSTMENT,
                idempotency_key=idem_key,
                note=reason,
                actor=request.user,
            )
    except CreditError as exc:
        raise AdminError(exc.status, exc.code, exc.message) from None

    _audit_log(
        request,
        action="member.credits_adjust",
        model_name="credits.creditwallet",
        object_id=str(account.pk),
        detail=f"POST {request.path} -> 200 (delta={delta})",
    )
    wallet = get_or_create_wallet(account)
    return {"wallet": serialize_wallet(wallet)}


@admin_credits_router.get("/credits/valuations", summary="List credit valuations")
def list_valuations(request):
    _require_admin_otp(request)
    rows = CreditValuation.objects.all()[:100]
    return {
        "active": active_valuations(),
        "items": [_valuation_out(r) for r in rows],
    }


@admin_credits_router.post(
    "/credits/valuations",
    response={201: dict},
    summary="Create a new credit valuation",
)
def create_valuation(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    currency = str(payload.get("currency") or "").strip().upper()
    if currency not in CurrencyCode.values:
        raise AdminError(400, VALIDATION, "Unknown currency.", {"currency": ["invalid"]})
    amount = _parse_decimal(payload.get("amountPerCredit"), "amountPerCredit")
    if amount <= 0:
        raise AdminError(400, VALIDATION, "amountPerCredit must be > 0.")

    row = CreditValuation.objects.create(
        currency=currency,
        amount_per_credit=amount,
        is_active=payload.get("isActive", True) is True,
        note=str(payload.get("note") or "")[:240],
        created_by=request.user,
    )
    _audit_log(
        request,
        action="credits.valuation_create",
        model_name="credits.creditvaluation",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> 201 ({currency}={amount})",
    )
    return 201, {"valuation": _valuation_out(row)}


@admin_credits_router.get("/credits/rate-cards", summary="List feature rate cards")
def list_rate_cards(request):
    _require_admin_otp(request)
    qs = FeatureRateCard.objects.all()
    service = (request.GET.get("serviceKey") or "").strip()
    if service:
        qs = qs.filter(service_key=service)
    return {"items": [_rate_card_out(r) for r in qs]}


@admin_credits_router.post(
    "/credits/rate-cards",
    response={201: dict},
    summary="Create a feature rate card",
)
def create_rate_card(request):
    _require_admin_otp(request)
    _check_csrf(request)
    payload = _json_body(request)
    feature_key = str(payload.get("featureKey") or "").strip()
    title_fa = str(payload.get("titleFa") or "").strip()
    title_en = str(payload.get("titleEn") or "").strip()
    if not feature_key or not title_fa or not title_en:
        raise AdminError(400, VALIDATION, "featureKey, titleFa and titleEn are required.")
    if FeatureRateCard.objects.filter(feature_key=feature_key).exists():
        raise AdminError(409, VALIDATION, "featureKey already exists.", {"featureKey": ["taken"]})

    unit_type = str(payload.get("unitType") or UnitType.REQUEST)
    if unit_type not in UnitType.values:
        raise AdminError(400, VALIDATION, "Unknown unitType.")
    rounding = str(payload.get("roundingMode") or RoundingMode.CEIL)
    if rounding not in RoundingMode.values:
        raise AdminError(400, VALIDATION, "Unknown roundingMode.")

    unit_size = _parse_decimal(payload.get("unitSize"), "unitSize", default=Decimal("1"))
    if unit_size <= 0:
        raise AdminError(400, VALIDATION, "unitSize must be > 0.")

    provider_cost_raw = payload.get("providerCostPerUnitUsd")
    provider_cost = (
        _parse_decimal(provider_cost_raw, "providerCostPerUnitUsd")
        if provider_cost_raw not in (None, "")
        else None
    )

    row = FeatureRateCard.objects.create(
        feature_key=feature_key[:80],
        service_key=str(payload.get("serviceKey") or "core").strip()[:48],
        title_fa=title_fa[:120],
        title_en=title_en[:120],
        unit_type=unit_type,
        unit_size=unit_size,
        rounding_mode=rounding,
        base_cost=int(payload.get("baseCost") or 0),
        unit_cost=int(payload.get("unitCost") if payload.get("unitCost") is not None else 1),
        min_cost=int(payload.get("minCost") or 0),
        free_daily_units=_parse_decimal(
            payload.get("freeDailyUnits"), "freeDailyUnits", default=Decimal("0")
        ),
        free_monthly_units=_parse_decimal(
            payload.get("freeMonthlyUnits"), "freeMonthlyUnits", default=Decimal("0")
        ),
        max_daily_credits_per_user=payload.get("maxDailyCreditsPerUser"),
        global_daily_credit_cap=payload.get("globalDailyCreditCap"),
        provider_cost_per_unit_usd=provider_cost,
        is_active=payload.get("isActive", True) is True,
    )
    _audit_log(
        request,
        action="credits.rate_card_create",
        model_name="credits.featureratecard",
        object_id=str(row.pk),
        detail=f"POST {request.path} -> 201 ({row.feature_key})",
    )
    return 201, {"rateCard": _rate_card_out(row)}


@admin_credits_router.patch(
    "/credits/rate-cards/{int:card_id}",
    summary="Update a feature rate card",
)
def update_rate_card(request, card_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = FeatureRateCard.objects.filter(pk=card_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such rate card.")
    payload = _json_body(request)
    if "serviceKey" in payload:
        row.service_key = str(payload["serviceKey"] or "core").strip()[:48]
    if "titleFa" in payload:
        row.title_fa = str(payload["titleFa"] or "").strip()[:120]
    if "titleEn" in payload:
        row.title_en = str(payload["titleEn"] or "").strip()[:120]
    if "unitType" in payload:
        if payload["unitType"] not in UnitType.values:
            raise AdminError(400, VALIDATION, "Unknown unitType.")
        row.unit_type = payload["unitType"]
    if "unitSize" in payload:
        unit_size = _parse_decimal(payload["unitSize"], "unitSize")
        if unit_size <= 0:
            raise AdminError(400, VALIDATION, "unitSize must be > 0.")
        row.unit_size = unit_size
    if "roundingMode" in payload:
        if payload["roundingMode"] not in RoundingMode.values:
            raise AdminError(400, VALIDATION, "Unknown roundingMode.")
        row.rounding_mode = payload["roundingMode"]
    for camel, snake in (
        ("baseCost", "base_cost"),
        ("unitCost", "unit_cost"),
        ("minCost", "min_cost"),
        ("maxDailyCreditsPerUser", "max_daily_credits_per_user"),
        ("globalDailyCreditCap", "global_daily_credit_cap"),
        ("isActive", "is_active"),
    ):
        if camel in payload:
            setattr(row, snake, payload[camel])
    if "freeDailyUnits" in payload:
        row.free_daily_units = _parse_decimal(payload["freeDailyUnits"], "freeDailyUnits")
    if "freeMonthlyUnits" in payload:
        row.free_monthly_units = _parse_decimal(payload["freeMonthlyUnits"], "freeMonthlyUnits")
    if "providerCostPerUnitUsd" in payload:
        raw_cost = payload["providerCostPerUnitUsd"]
        row.provider_cost_per_unit_usd = (
            _parse_decimal(raw_cost, "providerCostPerUnitUsd")
            if raw_cost not in (None, "")
            else None
        )
    row.save()
    _audit_log(
        request,
        action="credits.rate_card_update",
        model_name="credits.featureratecard",
        object_id=str(row.pk),
        detail=f"PATCH {request.path} -> 200 ({row.feature_key})",
    )
    return {"rateCard": _rate_card_out(row)}


@admin_credits_router.delete(
    "/credits/rate-cards/{int:card_id}",
    response={204: None},
    summary="Delete a feature rate card",
)
def delete_rate_card(request, card_id: int):
    _require_admin_otp(request)
    _check_csrf(request)
    row = FeatureRateCard.objects.filter(pk=card_id).first()
    if row is None:
        raise AdminError(404, NOT_FOUND, "No such rate card.")
    key = row.feature_key
    row.delete()
    _audit_log(
        request,
        action="credits.rate_card_delete",
        model_name="credits.featureratecard",
        object_id=str(card_id),
        detail=f"DELETE {request.path} -> 204 ({key})",
    )
    return 204, None


@admin_credits_router.get("/credits/ledger", summary="Global credit ledger")
def global_ledger(request):
    _require_admin_otp(request)
    params = request.GET
    page = _parse_positive_int(request, "page", params.get("page"), 1, 10_000)
    size = _parse_positive_int(request, "pageSize", params.get("pageSize"), 25, MAX_PAGE_SIZE)

    qs = CreditLedgerEntry.objects.select_related("wallet__account__user").all()
    entry_type = (params.get("entryType") or "").strip()
    if entry_type:
        qs = qs.filter(entry_type=entry_type)
    service = (params.get("serviceKey") or "").strip()
    if service:
        qs = qs.filter(service_key=service)
    query = (params.get("q") or "").strip()
    if query:
        qs = qs.filter(
            Q(feature_key__icontains=query)
            | Q(note__icontains=query)
            | Q(wallet__account__user__email__icontains=query)
        )

    total = qs.count()
    start = (page - 1) * size
    rows = list(qs[start : start + size])
    return {
        "items": [
            {
                **serialize_ledger_entry(r),
                "memberId": r.wallet.account_id,
                "memberEmail": r.wallet.account.user.email,
            }
            for r in rows
        ],
        "page": page,
        "pageSize": size,
        "total": total,
    }
