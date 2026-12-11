"""Internal service-to-service (S2S) access & credit metering endpoints (ADR-0013).

Authenticated with ``X-Service-Key`` checked constant-time against
``settings.INTERNAL_SERVICE_KEYS`` (comma-separated secrets). Intended for
satellite compute servers such as GPU speech-to-text or AI workers that do not
connect directly to the primary database.
"""

from __future__ import annotations

import json
import secrets
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.http import HttpRequest, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.access.evaluator import evaluate_access
from apps.credits.services import (
    CreditError,
    release_reservation,
    reserve_for_feature,
    settle_reservation,
)
from apps.membership.models import Account, AccountState


def _configured_keys() -> list[str]:
    raw = str(getattr(settings, "INTERNAL_SERVICE_KEYS", "") or "")
    return [part.strip() for part in raw.split(",") if part.strip()]


def _authorize_service(request: HttpRequest) -> JsonResponse | None:
    keys = _configured_keys()
    provided = request.headers.get("X-Service-Key", "")
    if not keys or not provided:
        return JsonResponse(
            {"code": "AUTH_FAILED", "message": "Service authentication failed."},
            status=401,
        )
    if not any(secrets.compare_digest(provided, k) for k in keys):
        return JsonResponse(
            {"code": "AUTH_FAILED", "message": "Service authentication failed."},
            status=403,
        )
    return None


def _parse_body(request: HttpRequest) -> tuple[dict | None, JsonResponse | None]:
    try:
        parsed = json.loads(request.body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError):
        return None, JsonResponse(
            {"code": "VALIDATION", "message": "Invalid JSON body."}, status=400
        )
    if not isinstance(parsed, dict):
        return None, JsonResponse(
            {"code": "VALIDATION", "message": "JSON object required."}, status=400
        )
    return parsed, None


@csrf_exempt
@require_http_methods(["POST"])
def internal_access_evaluate(request: HttpRequest):
    denied = _authorize_service(request)
    if denied is not None:
        return denied
    payload, err = _parse_body(request)
    if err is not None:
        return err

    account_id = payload.get("accountId")
    target_type = str(payload.get("targetType") or "").strip()
    target_key = str(payload.get("targetKey") or "").strip()
    if not target_type or not target_key:
        return JsonResponse(
            {"code": "VALIDATION", "message": "targetType and targetKey are required."},
            status=400,
        )
    account = None
    if account_id is not None:
        account = Account.objects.filter(pk=account_id).select_related("user").first()
    decision = evaluate_access(account, target_type, target_key)
    return JsonResponse({"decision": decision.to_dict()}, status=200)


@csrf_exempt
@require_http_methods(["POST"])
def internal_credits_reserve(request: HttpRequest):
    denied = _authorize_service(request)
    if denied is not None:
        return denied
    payload, err = _parse_body(request)
    if err is not None:
        return err

    account = Account.objects.filter(
        pk=payload.get("accountId"), state=AccountState.ACTIVE
    ).first()
    if account is None:
        return JsonResponse(
            {"code": "NOT_FOUND", "message": "Active member account not found."}, status=404
        )
    feature_key = str(payload.get("featureKey") or "").strip()
    idempotency_key = str(payload.get("idempotencyKey") or "").strip()
    if not feature_key or not idempotency_key:
        return JsonResponse(
            {"code": "VALIDATION", "message": "featureKey and idempotencyKey are required."},
            status=400,
        )
    try:
        estimated_units = Decimal(str(payload.get("estimatedUnits") or 0))
    except (InvalidOperation, ValueError):
        return JsonResponse(
            {"code": "VALIDATION", "message": "Invalid estimatedUnits."}, status=400
        )
    ttl_seconds = int(payload.get("ttlSeconds") or 900)
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}

    try:
        res = reserve_for_feature(
            account,
            feature_key=feature_key,
            estimated_units=estimated_units,
            idempotency_key=idempotency_key,
            ttl_seconds=ttl_seconds,
            metadata=metadata,
        )
    except CreditError as exc:
        return JsonResponse({"code": exc.code, "message": exc.message}, status=exc.status)

    return JsonResponse(
        {
            "reservationId": str(res.pk),
            "heldAmount": int(res.held_amount),
            "freeUnitsApplied": str((res.metadata or {}).get("freeUnitsApplied") or "0"),
            "expiresAt": res.expires_at.isoformat(),
        },
        status=200,
    )


@csrf_exempt
@require_http_methods(["POST"])
def internal_credits_settle(request: HttpRequest):
    denied = _authorize_service(request)
    if denied is not None:
        return denied
    payload, err = _parse_body(request)
    if err is not None:
        return err

    res_id = str(payload.get("reservationId") or "").strip()
    if not res_id:
        return JsonResponse(
            {"code": "VALIDATION", "message": "reservationId is required."}, status=400
        )
    try:
        actual_units = Decimal(str(payload.get("actualUnits") or 0))
    except (InvalidOperation, ValueError):
        return JsonResponse(
            {"code": "VALIDATION", "message": "Invalid actualUnits."}, status=400
        )
    metadata = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else None
    try:
        res = settle_reservation(res_id, actual_units=actual_units, metadata=metadata)
    except CreditError as exc:
        return JsonResponse({"code": exc.code, "message": exc.message}, status=exc.status)
    wallet = res.wallet
    refunded = max(0, int(res.held_amount) - int(res.settled_amount or 0))
    return JsonResponse(
        {
            "reservationId": str(res.pk),
            "settledAmount": int(res.settled_amount or 0),
            "refundedAmount": refunded,
            "balanceAfter": wallet.total_balance,
            "availableAfter": wallet.available_balance,
        },
        status=200,
    )


@csrf_exempt
@require_http_methods(["POST"])
def internal_credits_release(request: HttpRequest):
    denied = _authorize_service(request)
    if denied is not None:
        return denied
    payload, err = _parse_body(request)
    if err is not None:
        return err

    res_id = str(payload.get("reservationId") or "").strip()
    if not res_id:
        return JsonResponse(
            {"code": "VALIDATION", "message": "reservationId is required."}, status=400
        )
    reason = str(payload.get("reason") or "")
    try:
        res = release_reservation(res_id, reason=reason)
    except CreditError as exc:
        return JsonResponse({"code": exc.code, "message": exc.message}, status=exc.status)
    wallet = res.wallet
    return JsonResponse(
        {
            "reservationId": str(res.pk),
            "releasedAmount": int(res.held_amount),
            "balanceAfter": wallet.total_balance,
            "availableAfter": wallet.available_balance,
        },
        status=200,
    )
