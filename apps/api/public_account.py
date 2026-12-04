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
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.middleware.csrf import get_token
from django.utils import timezone
from ninja import Router

from apps.api.admin_common import AdminError, _check_csrf, _client_ip
from apps.content.models import Course, LifecycleStatus, Locale
from apps.membership import mailer, services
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
    return {
        "id": account.pk,
        "email": account.user.email,
        "displayName": account.display_name,
        "handle": account.handle,
        "locale": account.locale,
        "timezone": account.timezone,
        "bio": account.bio,
        "avatarId": account.avatar_id,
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
    return {
        "enrollments": len(rows),
        "coursesCompleted": sum(1 for r in rows if r.completed_at is not None),
        "lessonsDone": account.lesson_completions.count(),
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
    return _json(
        {
            "account": account_out(account),
            "memberships": [
                {"area": m.area, "role": m.role, "state": m.state}
                for m in account.memberships.all()
            ],
            "learning": _learning_summary(account),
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


@account_router.get("/account/export", summary="Everything the platform holds about the member")
def account_export(request):
    account = _current_account(request)
    progress = MemberProgress.objects.filter(account=account).first()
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
