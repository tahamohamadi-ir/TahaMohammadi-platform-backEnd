"""Public/member credit wallet API — ``/api/account/wallet*`` (ADR-0013)."""

from __future__ import annotations

from django.http import HttpRequest, JsonResponse
from ninja import Router

from apps.api.admin_common import AdminError, _parse_positive_int
from apps.credits.models import CreditLedgerEntry, CreditWallet
from apps.credits.services import active_valuations, get_or_create_wallet
from apps.membership.models import Account, AccountState

public_credits_router = Router()

MAX_PAGE_SIZE = 100


def _json(payload: dict, status: int = 200) -> JsonResponse:
    response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "no-store"
    return response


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


def serialize_wallet(wallet: CreditWallet) -> dict:
    return {
        "available": wallet.available_balance,
        "total": wallet.total_balance,
        "reserved": int(wallet.reserved_cached),
        "promo": int(wallet.balance_promo),
        "monthly": int(wallet.balance_monthly),
        "purchased": int(wallet.balance_purchased),
        "lifetimeEarned": int(wallet.lifetime_earned),
        "lifetimeSpent": int(wallet.lifetime_spent),
        "updatedAt": wallet.updated_at.isoformat(),
    }


def serialize_ledger_entry(row: CreditLedgerEntry) -> dict:
    return {
        "id": row.pk,
        "entryType": row.entry_type,
        "bucket": row.bucket,
        "delta": int(row.delta),
        "balanceAfter": int(row.balance_after),
        "expiresAt": row.expires_at.isoformat() if row.expires_at else None,
        "serviceKey": row.service_key,
        "featureKey": row.feature_key,
        "unitType": row.unit_type,
        "unitsConsumed": str(row.units_consumed) if row.units_consumed is not None else None,
        "referenceType": row.reference_type,
        "referenceId": row.reference_id,
        "note": row.note,
        "createdAt": row.created_at.isoformat(),
    }


@public_credits_router.get("/account/wallet", summary="Member credit wallet and active valuations")
def account_wallet(request: HttpRequest):
    account = _require_member(request)
    wallet = get_or_create_wallet(account)
    return _json(
        {
            "wallet": serialize_wallet(wallet),
            "valuations": active_valuations(),
        }
    )


@public_credits_router.get("/account/wallet/ledger", summary="Paginated credit ledger")
def account_wallet_ledger(request: HttpRequest):
    account = _require_member(request)
    wallet = get_or_create_wallet(account)
    params = request.GET
    page = _parse_positive_int(request, "page", params.get("page"), 1, 10_000)
    size = _parse_positive_int(request, "pageSize", params.get("pageSize"), 25, MAX_PAGE_SIZE)

    qs = CreditLedgerEntry.objects.filter(wallet=wallet)
    total = qs.count()
    start = (page - 1) * size
    items = list(qs[start : start + size])
    return _json(
        {
            "items": [serialize_ledger_entry(r) for r in items],
            "page": page,
            "pageSize": size,
            "total": total,
        }
    )
