"""Request-level access guards for public/member APIs."""

from __future__ import annotations

from django.http import HttpRequest

from apps.access.evaluator import AccessDecision, evaluate_access
from apps.api.admin_common import AdminError
from apps.membership.models import Account, AccountState


def resolve_request_account(request: HttpRequest) -> Account | None:
    user = getattr(request, "user", None)
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return Account.objects.filter(user=user).select_related("user").first()


def require_access(
    request: HttpRequest,
    target_type: str,
    target_key: str,
    *,
    chapter_key: str | None = None,
) -> AccessDecision:
    """Evaluate access for the current request; raise AdminError on denial."""
    account = resolve_request_account(request)
    is_member_session = bool(
        getattr(request, "session", None) is not None
        and request.session.get("member_session")
    )
    user = None if is_member_session else getattr(request, "user", None)

    if account is not None and account.state == AccountState.SUSPENDED:
        raise AdminError(403, "ACCOUNT_SUSPENDED", "This account is suspended.")
    if account is not None and account.state == AccountState.CLOSED:
        raise AdminError(403, "ACCOUNT_CLOSED", "This account is closed.")

    decision = evaluate_access(
        account, target_type, target_key, user=user, chapter_key=chapter_key
    )
    if decision.allowed:
        return decision

    if decision.reason == "auth_required":
        raise AdminError(401, "AUTH_REQUIRED", "Sign in required.")
    if decision.reason == "quota_exhausted":
        raise AdminError(409, "QUOTA_EXHAUSTED", "Remaining quota for this access is exhausted.")
    if decision.reason == "credit_required":
        raise AdminError(
            402,
            "INSUFFICIENT_CREDITS",
            "Credits or an entitlement are required for this resource.",
        )
    if decision.reason == "entitlement_required":
        raise AdminError(
            403,
            "ENTITLEMENT_REQUIRED",
            "An active plan or entitlement is required.",
        )
    raise AdminError(403, "ACCESS_DENIED", "Access denied.")
