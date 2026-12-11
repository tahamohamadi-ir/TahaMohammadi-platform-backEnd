"""Member account API — ``/api/account/*`` (ADR-0012, membership contract §2–3).

Same-origin session cookie plus an explicit CSRF check, matching the accepted
delivery topology (``Docs/03-contracts/AUTH-CONTRACT.md``). Responses follow the
shared error envelope ``{"code", "message", "field_errors"}`` and are always
``Cache-Control: no-store``.

Two rules in this module are security contract, not style:

- The login endpoint sets ``member_session = True``. The staff guards refuse any
  session carrying that flag, so this path can never reach ``/api/v1/admin/`` or
  ``/staff/`` even with a staff user's own password.
- Registration and password reset answer identically for a known and an unknown
  address, so neither endpoint reveals who has an account.
"""

from __future__ import annotations

import json

from django.conf import settings as django_settings
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from ninja import Router

from apps.access.models import Entitlement, MemberGroupMembership
from apps.api.admin_common import AdminError, _check_csrf, _client_ip
from apps.content.models import Course, LearningBadge, LifecycleStatus, Locale
from apps.credits.models import CreditLedgerEntry
from apps.credits.services import get_or_create_wallet
from apps.growth.models import PromoCode, ReferralEvent, RewardPointLedgerEntry
from apps.growth.services import get_or_create_point_wallet, get_or_create_referral_code
from apps.media.public_urls import public_media_url
from apps.membership import mailer, services
from apps.membership.avatar import InvalidAvatarError, save_member_avatar
from apps.membership.models import (
    Account,
    AccountState,
    EnrollmentSource,
    MemberProgress,
    MembershipArea,
)
from apps.membership.throttle import allow, reset
from apps.security.models import AuditLog

account_router = Router()

MAX_BODY_BYTES = 64 * 1024
EDITABLE_FIELDS = {
    "displayName",
    "handle",
    "locale",
    "timezone",
    "bio",
    "publicProfile",
    "marketingOptIn",
    "avatarId",
}


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


def _json(payload: dict | None, status: int = 200) -> JsonResponse | HttpResponse:
    if payload is None:
        response: HttpResponse = HttpResponse(status=status)
    else:
        response = JsonResponse(payload, status=status)
    response["Cache-Control"] = "no-store"
    return response


def _error(status: int, code: str, message: str, fields: dict | None = None):
    return _json(
        {"code": code, "message": message, "field_errors": dict(fields or {})}, status
    )


def _service_error(exc: services.ServiceError):
    status = {
        "CONSENT_REQUIRED": 422,
        "TOKEN_INVALID": 400,
        "TOKEN_EXPIRED": 400,
        "EMAIL_TAKEN": 409,
        "ACCOUNT_CLOSED": 403,
        "INVALID_PROGRESS": 422,
        "STALE_REVISION": 409,
        "ALREADY_ENROLLED": 409,
        "NOT_FOUND": 404,
        "PROMO_INVALID": 400,
        "PROMO_EXHAUSTED": 409,
        "SELF_REFERRAL_FORBIDDEN": 422,
    }.get(exc.code, 400)
    return _error(status, exc.code, exc.message, exc.fields)


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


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


def _current_account(request: HttpRequest) -> Account:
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


def _audit(request, action: str, account_id: object, status: int) -> None:
    """Member audit rows carry the action, the id and the status. No PII."""
    AuditLog.objects.create(
        user=request.user if request.user.is_authenticated else None,
        action=action,
        model_name="membership.account",
        object_id=str(account_id or ""),
        ip=_client_ip(request),
        detail=f"{request.method} {request.path} -> {status}",
    )


# ---------------------------------------------------------------------------
# Projections
# ---------------------------------------------------------------------------


def account_out(account: Account) -> dict:
    avatar_url = (
        public_media_url(account.avatar)
        if account.avatar is not None and account.avatar.is_active
        else None
    )
    return {
        "id": account.pk,
        "email": account.user.email,
        "displayName": account.display_name,
        "handle": account.handle,
        "locale": account.locale,
        "timezone": account.timezone,
        "bio": account.bio,
        "avatarId": account.avatar_id,
        "avatarUrl": avatar_url,
        "state": account.state,
        "emailVerified": account.email_verified,
        "publicProfile": account.public_profile,
        "marketingOptIn": account.marketing_opt_in,
        "createdAt": account.created_at.isoformat(),
    }


def enrollment_out(row) -> dict:
    return {
        "courseId": row.course_id,
        "courseSlug": row.course.slug,
        "courseTitle": row.course.title,
        "locale": row.course.locale,
        "state": row.state,
        "lessonsDone": row.lessons_done,
        "lessonsTotal": row.lessons_total,
        "percentComplete": row.percent_complete,
        "lastActivityAt": row.last_activity_at.isoformat() if row.last_activity_at else None,
        "completedAt": row.completed_at.isoformat() if row.completed_at else None,
    }


def _learning_summary(account: Account) -> dict:
    rows = list(account.enrollments.select_related("course"))
    progress = MemberProgress.objects.filter(account=account).values_list("data", flat=True).first()
    raw_game = progress.get("game") if isinstance(progress, dict) else None
    game = raw_game if isinstance(raw_game, dict) else {}
    streak_raw = game.get("streak")
    streak = (
        int(streak_raw.get("current") or 0)
        if isinstance(streak_raw, dict)
        else int(streak_raw or 0)
    )
    detail = services.learning_detail_for_account(account)
    return {
        "enrollments": len(rows),
        "coursesCompleted": sum(1 for r in rows if r.completed_at is not None),
        "lessonsDone": account.lesson_completions.count(),
        "xp": int(game.get("xp") or 0),
        "streak": streak,
        "continueLesson": detail["continueLesson"],
    }


# ---------------------------------------------------------------------------
# Session
# ---------------------------------------------------------------------------


@account_router.get("/account/csrf", summary="Set the CSRF cookie for member requests")
def account_csrf(request):
    return _json({"csrfToken": get_token(request)})


@account_router.post("/account/register", summary="Register a member account")
def account_register(request):
    payload = _body(request)
    if not getattr(django_settings, "MEMBER_REGISTRATION_OPEN", True):
        return _error(403, "FORBIDDEN", "Registration is closed.")
    if not allow("register", _client_ip(request)):
        return _error(429, "RATE_LIMITED", "Too many attempts. Try again later.")
    email = str(payload.get("email") or "").strip()
    password = str(payload.get("password") or "")
    if "@" not in email or len(email) > 254:
        return _error(
            422, "VALIDATION", "A valid email address is required.", {"email": ["invalid"]}
        )
    try:
        validate_password(password)
    except DjangoValidationError as exc:
        return _error(
            422, "PASSWORD_WEAK", "Choose a stronger password.", {"password": list(exc.messages)}
        )
    if not mailer.mail_configured():
        return _error(503, "EMAIL_UNAVAILABLE", "Account mail is not configured.")
    try:
        account, token = services.register(
            email=email,
            password=password,
            display_name=str(payload.get("displayName") or ""),
            locale=str(payload.get("locale") or "fa"),
            consent=payload.get("consent") is True,
            referral_code=str(payload.get("referralCode") or ""),
            invite_code=str(payload.get("inviteCode") or ""),
        )
    except services.ServiceError as exc:
        return _service_error(exc)
    if account is not None and token is not None:
        try:
            mailer.send(
                "verify_email",
                account.user.email,
                locale=account.locale,
                link=services.account_link("verify", token, account.locale),
            )
        except mailer.EmailUnavailable:
            # The reader was told nothing was created, so nothing is.
            services.discard_registration(account)
            return _error(503, "EMAIL_UNAVAILABLE", "Account mail could not be sent.")
        _audit(request, "member.register", account.pk, 202)
    # Identical answer whether or not the address was already registered.
    return _json({"status": "pending"}, 202)


@account_router.post("/account/verify-email", summary="Confirm a member email address")
def account_verify_email(request):
    payload = _body(request)
    try:
        account = services.verify_email(str(payload.get("token") or ""))
    except services.ServiceError as exc:
        return _service_error(exc)
    _audit(request, "member.verify_email", account.pk, 200)
    return _json({"account": account_out(account)})


@account_router.post("/account/verification/resend", summary="Re-send the verification mail")
def account_resend_verification(request):
    payload = _body(request)
    email = str(payload.get("email") or "").strip().lower()
    if not allow("register", _client_ip(request)):
        return _error(429, "RATE_LIMITED", "Too many attempts. Try again later.")
    account = (
        Account.objects.filter(user__email__iexact=email, state=AccountState.PENDING)
        .select_related("user")
        .first()
    )
    if account is not None and allow("verify_resend", str(account.pk)):
        try:
            services.send_verification(account)
        except mailer.EmailUnavailable:
            return _error(503, "EMAIL_UNAVAILABLE", "Account mail is not configured.")
    return _json({"status": "sent"}, 202)


@account_router.post("/account/login", summary="Sign a member in")
def account_login(request):
    payload = _body(request)
    _check_csrf(request)
    email = str(payload.get("email") or "").strip().lower()
    password = str(payload.get("password") or "")
    ip = _client_ip(request)
    if not allow("login_ip", ip) or not allow("login_email", email):
        return _error(429, "RATE_LIMITED", "Too many attempts. Try again later.")
    user = authenticate(request, username=email, password=password)
    if user is None:
        return _error(401, "CREDENTIALS_INVALID", "Email or password is wrong.")
    account = Account.objects.filter(user=user).select_related("user").first()
    if account is None:
        # A staff-only user has no member account; do not say which it was.
        return _error(401, "CREDENTIALS_INVALID", "Email or password is wrong.")
    if account.state == AccountState.SUSPENDED:
        return _error(403, "ACCOUNT_SUSPENDED", "This account is suspended.")
    if account.state == AccountState.CLOSED:
        return _error(403, "ACCOUNT_CLOSED", "This account is closed.")
    if not account.email_verified:
        return _error(403, "EMAIL_UNVERIFIED", "Confirm your email address first.")
    login(request, user)
    # Privilege boundary (membership contract §7): this session is a member
    # session and the staff guards refuse it.
    request.session["member_session"] = True
    reset("login_email", email)
    Account.objects.filter(pk=account.pk).update(last_seen_at=timezone.now())
    _audit(request, "member.login", account.pk, 200)
    return _json({"account": account_out(account)})


@account_router.post("/account/logout", summary="Sign a member out")
def account_logout(request):
    _check_csrf(request)
    account_id = getattr(getattr(request.user, "account", None), "pk", None)
    if request.user.is_authenticated:
        _audit(request, "member.logout", account_id, 204)
        logout(request)
    return _json(None, 204)


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


@account_router.get("/account/me", summary="The signed-in member's account")
def account_me(request):
    account = _current_account(request)
    Account.objects.filter(pk=account.pk).update(last_seen_at=timezone.now())
    groups = list(
        MemberGroupMembership.objects.filter(account=account, group__is_active=True)
        .select_related("group")
        .order_by("group__slug")
    )
    group_ids = [g.group_id for g in groups]
    owner_q = Q(account=account)
    if group_ids:
        owner_q |= Q(group_id__in=group_ids)
    now = timezone.now()
    ent_count = (
        Entitlement.objects.filter(owner_q, revoked_at__isnull=True, starts_at__lte=now)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
        .count()
    )
    wallet = get_or_create_wallet(account)
    point_wallet = get_or_create_point_wallet(account)
    ref_code = get_or_create_referral_code(account)
    return _json(
        {
            "account": account_out(account),
            "memberships": [
                {"area": m.area, "role": m.role, "state": m.state}
                for m in account.memberships.all()
            ],
            "groups": [
                {
                    "id": g.group_id,
                    "slug": g.group.slug,
                    "nameFa": g.group.name_fa,
                    "nameEn": g.group.name_en,
                }
                for g in groups
            ],
            "learning": _learning_summary(account),
            "entitlementsCount": ent_count,
            "credits": {
                "available": wallet.available_balance,
                "reserved": int(wallet.reserved_cached),
                "promo": int(wallet.balance_promo),
                "monthly": int(wallet.balance_monthly),
                "purchased": int(wallet.balance_purchased),
            },
            "rewards": {
                "points": int(point_wallet.balance_cached),
                "lifetimeEarned": int(point_wallet.lifetime_earned),
                "referralCode": ref_code.code,
            },
        }
    )


@account_router.patch("/account/me", summary="Update the member's own profile")
def account_update_me(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    unknown = sorted(set(payload) - EDITABLE_FIELDS)
    if unknown:
        return _error(422, "VALIDATION", "Unknown fields.", {f: ["unknown"] for f in unknown})

    if "displayName" in payload:
        account.display_name = str(payload["displayName"] or "").strip()[:80]
    if "handle" in payload:
        raw = str(payload["handle"] or "").strip().lower() or None
        if raw is not None:
            if not (3 <= len(raw) <= 40) or not raw.replace("-", "").replace("_", "").isalnum():
                return _error(422, "VALIDATION", "Invalid handle.", {"handle": ["invalid"]})
            taken = Account.objects.filter(handle=raw).exclude(pk=account.pk).exists()
            if taken:
                return _error(409, "HANDLE_TAKEN", "This handle is taken.", {"handle": ["taken"]})
        account.handle = raw
    if "locale" in payload:
        value = str(payload["locale"] or "")
        if value not in Locale.values:
            return _error(422, "VALIDATION", "Unknown locale.", {"locale": ["invalid"]})
        account.locale = value
    if "timezone" in payload:
        account.timezone = str(payload["timezone"] or "")[:64]
    if "bio" in payload:
        bio = str(payload["bio"] or "")
        if len(bio) > 600:
            return _error(422, "VALIDATION", "Bio is too long.", {"bio": ["too_long"]})
        account.bio = bio
    if "publicProfile" in payload:
        account.public_profile = payload["publicProfile"] is True
    if "marketingOptIn" in payload:
        account.marketing_opt_in = payload["marketingOptIn"] is True
    if "avatarId" in payload:
        from apps.media.models import Media

        raw_id = payload["avatarId"]
        if raw_id in (None, ""):
            account.avatar = None
        else:
            media = Media.objects.filter(pk=raw_id, is_active=True).first()
            if media is None:
                return _error(422, "VALIDATION", "Unknown avatar.", {"avatarId": ["invalid"]})
            account.avatar = media
    account.save()
    _audit(request, "member.profile_update", account.pk, 200)
    return _json({"account": account_out(account)})


@account_router.post("/account/password", summary="Change the member's own password")
def account_change_password(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    current = str(payload.get("currentPassword") or "")
    new = str(payload.get("newPassword") or "")
    if not account.user.check_password(current):
        return _error(403, "CREDENTIALS_INVALID", "The current password is wrong.")
    try:
        validate_password(new, user=account.user)
    except DjangoValidationError as exc:
        return _error(
            422,
            "PASSWORD_WEAK",
            "Choose a stronger password.",
            {"newPassword": list(exc.messages)},
        )
    account.user.set_password(new)
    account.user.save(update_fields=["password"])
    services.drop_other_sessions(account.user, keep_session_key=request.session.session_key)
    # Keep this browser signed in: a new password changes the session auth hash,
    # so the session needs the new one or Django signs this browser out too.
    update_session_auth_hash(request, account.user)
    request.session["member_session"] = True
    _audit(request, "member.password_change", account.pk, 204)
    return _json(None, 204)


@account_router.post("/account/password/reset", summary="Ask for a password-reset link")
def account_reset_request(request):
    payload = _body(request)
    ip = _client_ip(request)
    if not allow("reset_ip", ip):
        return _error(429, "RATE_LIMITED", "Too many attempts. Try again later.")
    email = str(payload.get("email") or "").strip().lower()
    locale = str(payload.get("locale") or "fa")
    account = Account.objects.filter(user__email__iexact=email).first()
    if account is None or allow("reset_account", str(account.pk)):
        try:
            services.request_password_reset(email, locale)
        except mailer.EmailUnavailable:
            return _error(503, "EMAIL_UNAVAILABLE", "Account mail is not configured.")
    # Identical answer for a known and an unknown address.
    return _json({"status": "sent"}, 202)


@account_router.post("/account/password/reset/confirm", summary="Set a new password from a link")
def account_reset_confirm(request):
    payload = _body(request)
    token = str(payload.get("token") or "")
    new = str(payload.get("newPassword") or "")
    row = None
    try:
        from apps.membership.models import AccountToken, TokenPurpose
        from apps.membership.tokens import hash_token

        row = (
            AccountToken.objects.filter(
                token_hash=hash_token(token), purpose=TokenPurpose.RESET_PASSWORD
            )
            .select_related("account__user")
            .first()
        )
        validate_password(new, user=row.account.user if row else None)
    except DjangoValidationError as exc:
        return _error(
            422,
            "PASSWORD_WEAK",
            "Choose a stronger password.",
            {"newPassword": list(exc.messages)},
        )
    try:
        account = services.confirm_password_reset(token, new)
    except services.ServiceError as exc:
        return _service_error(exc)
    _audit(request, "member.password_reset", account.pk, 204)
    return _json(None, 204)


@account_router.post("/account/email", summary="Ask to move the account to a new address")
def account_email_change(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    if not account.user.check_password(str(payload.get("password") or "")):
        return _error(403, "CREDENTIALS_INVALID", "The current password is wrong.")
    new_email = str(payload.get("email") or "").strip()
    if "@" not in new_email or len(new_email) > 254:
        return _error(
            422, "VALIDATION", "A valid email address is required.", {"email": ["invalid"]}
        )
    if not allow("email_change", str(account.pk)):
        return _error(429, "RATE_LIMITED", "Too many attempts. Try again later.")
    try:
        services.request_email_change(account, new_email)
    except services.ServiceError as exc:
        return _service_error(exc)
    except mailer.EmailUnavailable:
        return _error(503, "EMAIL_UNAVAILABLE", "Account mail is not configured.")
    _audit(request, "member.email_change_request", account.pk, 202)
    return _json({"status": "sent"}, 202)


@account_router.post("/account/email/confirm", summary="Confirm a new email address")
def account_email_confirm(request):
    payload = _body(request)
    try:
        account = services.confirm_email_change(str(payload.get("token") or ""))
    except services.ServiceError as exc:
        return _service_error(exc)
    _audit(request, "member.email_change", account.pk, 200)
    return _json({"account": account_out(account)})


@account_router.post("/account/avatar", summary="Upload and sanitize a member avatar")
def account_upload_avatar(request):
    account = _current_account(request)
    _check_csrf(request)
    if not allow("avatar_upload", str(account.pk)):
        return _error(429, "RATE_LIMITED", "Too many avatar uploads. Try again later.")
    upload = request.FILES.get("file") or request.FILES.get("avatar")
    if upload is None:
        return _error(422, "INVALID_AVATAR", "An image file is required.", {"file": ["required"]})
    raw = upload.read()
    try:
        save_member_avatar(account, raw)
    except InvalidAvatarError as exc:
        return _error(422, "INVALID_AVATAR", str(exc), {"file": ["invalid"]})
    _audit(request, "member.avatar_update", account.pk, 200)
    return _json({"account": account_out(account)})


@account_router.delete("/account/avatar", summary="Remove the member's avatar")
def account_delete_avatar(request):
    account = _current_account(request)
    _check_csrf(request)
    if account.avatar is not None:
        old = account.avatar
        account.avatar = None
        account.save(update_fields=["avatar", "updated_at"])
        if old.title == f"avatar-{account.pk}":
            old.is_active = False
            old.save(update_fields=["is_active", "updated_at"])
    _audit(request, "member.avatar_delete", account.pk, 200)
    return _json({"account": account_out(account)})


@account_router.get("/members/{handle}", summary="Opt-in public member profile")
def public_member_profile(request, handle: str):
    if not allow("public_member_profile", _client_ip(request)):
        return _error(429, "RATE_LIMITED", "Too many requests.")
    clean = (handle or "").strip().lower()
    account = (
        Account.objects.filter(
            handle=clean, state=AccountState.ACTIVE, public_profile=True
        )
        .select_related("avatar")
        .first()
    )
    if account is None:
        return _error(404, "NOT_FOUND", "Public profile not found.")
    avatar_url = (
        public_media_url(account.avatar)
        if account.avatar is not None and account.avatar.is_active
        else None
    )
    enrollments = list(account.enrollments.select_related("course"))
    progress = MemberProgress.objects.filter(account=account).values_list("data", flat=True).first()
    raw_game = progress.get("game") if isinstance(progress, dict) else None
    game = raw_game if isinstance(raw_game, dict) else {}
    earned_map = game.get("badges") if isinstance(game.get("badges"), dict) else {}
    badge_rows = []
    if earned_map:
        for b in LearningBadge.objects.filter(
            locale=account.locale, slug__in=list(earned_map.keys()), enabled=True
        ):
            badge_rows.append({"slug": b.slug, "title": b.title, "icon": b.icon})
    return _json(
        {
            "profile": {
                "displayName": account.display_name,
                "handle": account.handle,
                "bio": account.bio,
                "locale": account.locale,
                "avatarUrl": avatar_url,
                "joinedAt": account.created_at.isoformat(),
                "coursesCompleted": sum(1 for r in enrollments if r.completed_at is not None),
                "lessonsDone": account.lesson_completions.count(),
                "enrollments": [
                    {
                        "courseSlug": r.course.slug,
                        "courseTitle": r.course.title,
                        "locale": r.course.locale,
                        "state": r.state,
                        "percentComplete": r.percent_complete,
                    }
                    for r in enrollments
                ],
                "badges": badge_rows,
            }
        }
    )


@account_router.get("/account/export", summary="Everything the platform holds about the member")
def account_export(request):
    account = _current_account(request)
    progress = MemberProgress.objects.filter(account=account).first()
    wallet = get_or_create_wallet(account)
    point_wallet = get_or_create_point_wallet(account)
    groups = list(
        MemberGroupMembership.objects.filter(account=account).select_related("group")
    )
    entitlements = list(Entitlement.objects.filter(account=account).select_related("plan"))
    credit_entries = list(CreditLedgerEntry.objects.filter(wallet=wallet)[:500])
    point_entries = list(RewardPointLedgerEntry.objects.filter(wallet=point_wallet)[:500])
    personal_codes = list(PromoCode.objects.filter(assigned_to_account=account))
    referrals = list(ReferralEvent.objects.filter(referrer=account))
    return _json(
        {
            "account": account_out(account),
            "memberships": [
                {
                    "area": m.area,
                    "role": m.role,
                    "state": m.state,
                    "grantedAt": m.granted_at.isoformat(),
                }
                for m in account.memberships.all()
            ],
            "groups": [
                {"slug": g.group.slug, "nameFa": g.group.name_fa, "nameEn": g.group.name_en}
                for g in groups
            ],
            "entitlements": [
                {
                    "id": e.pk,
                    "scopeType": e.scope_type,
                    "scopeKey": e.scope_key,
                    "source": e.source,
                    "quotaTotal": e.quota_total,
                    "quotaUsed": e.quota_used,
                    "expiresAt": e.expires_at.isoformat() if e.expires_at else None,
                    "revokedAt": e.revoked_at.isoformat() if e.revoked_at else None,
                }
                for e in entitlements
            ],
            "creditWallet": {
                "available": wallet.available_balance,
                "reserved": int(wallet.reserved_cached),
                "promo": int(wallet.balance_promo),
                "monthly": int(wallet.balance_monthly),
                "purchased": int(wallet.balance_purchased),
            },
            "creditLedger": [
                {
                    "entryType": c.entry_type,
                    "bucket": c.bucket,
                    "delta": int(c.delta),
                    "balanceAfter": int(c.balance_after),
                    "featureKey": c.feature_key,
                    "note": c.note,
                    "createdAt": c.created_at.isoformat(),
                }
                for c in credit_entries
            ],
            "rewardPoints": {
                "balance": int(point_wallet.balance_cached),
                "lifetimeEarned": int(point_wallet.lifetime_earned),
                "lifetimeSpent": int(point_wallet.lifetime_spent),
            },
            "rewardPointLedger": [
                {
                    "eventType": p.event_type,
                    "delta": int(p.delta),
                    "balanceAfter": int(p.balance_after),
                    "note": p.note,
                    "createdAt": p.created_at.isoformat(),
                }
                for p in point_entries
            ],
            "personalPromoCodes": [
                {"code": pc.code, "kind": pc.kind, "usedCount": pc.used_count}
                for pc in personal_codes
            ],
            "referrals": [
                {"status": r.status, "createdAt": r.created_at.isoformat()}
                for r in referrals
            ],
            "enrollments": [
                enrollment_out(r) for r in account.enrollments.select_related("course")
            ],
            "lessonCompletions": [
                {
                    "lessonId": c.lesson_id,
                    "courseId": c.course_id,
                    "doneAt": c.done_at.isoformat() if c.done_at else None,
                    "quizCorrect": c.quiz_correct,
                    "quizTotal": c.quiz_total,
                }
                for c in account.lesson_completions.all()
            ],
            "progress": {"rev": progress.rev, "data": progress.data} if progress else None,
        }
    )


@account_router.post("/account/close", summary="Close and anonymize the member's own account")
def account_close(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    if not account.user.check_password(str(payload.get("password") or "")):
        return _error(403, "CREDENTIALS_INVALID", "The current password is wrong.")
    if payload.get("confirm") is not True:
        return _error(422, "VALIDATION", "Confirmation is required.", {"confirm": ["required"]})
    _audit(request, "member.close", account.pk, 204)
    services.close_account(account)
    logout(request)
    return _json(None, 204)


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------


@account_router.get("/account/progress", summary="Read the member's learning document")
def account_progress_read(request):
    account = _current_account(request)
    row, _ = MemberProgress.objects.get_or_create(account=account)
    return _json({"rev": row.rev, "data": row.data})


@account_router.put("/account/progress", summary="Replace the member's learning document")
def account_progress_write(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    if not allow("progress_write", str(account.pk)):
        return _error(429, "RATE_LIMITED", "Too many attempts. Try again later.")
    rev = payload.get("rev")
    try:
        row = services.write_progress(account, payload.get("data"), rev)
    except services.ServiceError as exc:
        if exc.code == "STALE_REVISION":
            stored, _ = MemberProgress.objects.get_or_create(account=account)
            return _json({"rev": stored.rev, "data": stored.data}, 409)
        return _service_error(exc)
    return _json({"rev": row.rev})


@account_router.get("/account/learning/enrollments", summary="The member's course enrollments")
def account_enrollments(request):
    account = _current_account(request)
    rows = account.enrollments.select_related("course")
    return _json({"enrollments": [enrollment_out(r) for r in rows]})


@account_router.get(
    "/account/learning/progress-detail",
    summary="Per-course completed lessons, quiz scores and continue link",
)
def account_progress_detail(request):
    account = _current_account(request)
    return _json(services.learning_detail_for_account(account))


def _course_from_payload(payload: dict) -> Course | None:
    slug = str(payload.get("courseSlug") or "").strip()
    locale = str(payload.get("locale") or "").strip()
    if not slug or locale not in Locale.values:
        return None
    return Course.objects.filter(
        slug=slug, locale=locale, status=LifecycleStatus.PUBLISHED
    ).first()


@account_router.post("/account/learning/enroll", summary="Enroll in a published course")
def account_enroll(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    course = _course_from_payload(payload)
    if course is None:
        return _error(404, "NOT_FOUND", "No such published course.")
    if not account.memberships.filter(
        area=MembershipArea.LEARNING, state="active"
    ).exists():
        return _error(403, "FORBIDDEN", "Learning membership is required.")
    try:
        row = services.enroll(account, course=course, source=EnrollmentSource.SELF)
    except services.ServiceError as exc:
        return _service_error(exc)
    _audit(request, "member.enroll", account.pk, 201)
    return _json({"enrollment": enrollment_out(row)}, 201)


@account_router.post("/account/learning/unenroll", summary="Archive a course enrollment")
def account_unenroll(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    course = _course_from_payload(payload)
    if course is None:
        return _error(404, "NOT_FOUND", "No such published course.")
    services.unenroll(account, course)
    _audit(request, "member.unenroll", account.pk, 204)
    return _json(None, 204)


@account_router.post("/account/learning/claim-sync", summary="Claim an anonymous progress code")
def account_claim_sync(request):
    account = _current_account(request)
    _check_csrf(request)
    payload = _body(request)
    try:
        row = services.claim_anonymous_code(account, str(payload.get("code") or ""))
    except services.ServiceError as exc:
        return _service_error(exc)
    _audit(request, "member.claim_sync", account.pk, 200)
    return _json({"rev": row.rev})
