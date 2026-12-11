"""Member account surface — /api/account/* (ADR-0012, membership contract §2).

Covers registration (including the no-enumeration rule), verification, login
and its refusals, profile edits, password change and reset, email change,
export, closure, and the privilege boundary that keeps a member session out of
the staff surfaces.
"""

import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client

from apps.membership import tokens
from apps.membership.models import (
    Account,
    AccountState,
    AccountToken,
    MemberProgress,
    Membership,
    MembershipArea,
    TokenPurpose,
)
from apps.security.models import AuditLog

User = get_user_model()

STRONG = "correct-horse-battery-7"
STRONGER = "another-correct-horse-9"


@pytest.fixture(autouse=True)
def _mail_configured(settings):
    settings.EMAIL_HOST = "smtp.example.com"
    settings.MEMBER_ACCOUNT_BASE_URL = "https://example.test"
    settings.MEMBER_REGISTRATION_OPEN = True
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def api() -> Client:
    """A client carrying a valid CSRF token, as the public site does."""
    client = Client(enforce_csrf_checks=True)
    token = client.get("/api/account/csrf").json()["csrfToken"]
    client.defaults["HTTP_X_CSRFTOKEN"] = token
    return client


def link_token(body: str) -> str:
    """The token from a mailed link (the body continues after the URL)."""
    match = re.search(r"token=([A-Za-z0-9_\-]+)", body)
    assert match, body
    return match.group(1)


def post(client: Client, path: str, payload: dict):
    return client.post(path, data=json.dumps(payload), content_type="application/json")


def patch(client: Client, path: str, payload: dict):
    return client.patch(path, data=json.dumps(payload), content_type="application/json")


def register(client: Client, email="reader@example.com", password=STRONG, **extra):
    payload = {
        "email": email,
        "password": password,
        "displayName": "Reader",
        "locale": "fa",
        "consent": True,
        **extra,
    }
    return post(client, "/api/account/register", payload)


def make_member(email="reader@example.com", password=STRONG, state=AccountState.ACTIVE):
    """An account in the given state without going through the HTTP surface."""
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=password)
    account = Account.objects.create(user=user, state=state, display_name="Reader", locale="fa")
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
    MemberProgress.objects.create(account=account, data={})
    if state == AccountState.ACTIVE:
        account.mark_verified()
    return account


@pytest.fixture
def member(db):
    return make_member()


def refresh_csrf(client: Client) -> None:
    """Django rotates the CSRF token on login, so a real client re-reads it."""
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/account/csrf").json()["csrfToken"]


def sign_in(client: Client, member, password=STRONG):
    response = post(
        client, "/api/account/login", {"email": member.user.email, "password": password}
    )
    assert response.status_code == 200, response.content
    refresh_csrf(client)
    return response


@pytest.fixture
def signed_in(api, member):
    sign_in(api, member)
    return api


# ---------------------------------------------------------------------------
# Registration and verification
# ---------------------------------------------------------------------------


def test_register_creates_pending_account_with_learning_membership(api, db):
    response = register(api)

    assert response.status_code == 202
    assert response.json() == {"status": "pending"}
    assert response["Cache-Control"] == "no-store"
    account = Account.objects.get()
    assert account.state == AccountState.PENDING
    assert account.email_verified is False
    assert account.user.is_staff is False
    assert account.memberships.get().area == MembershipArea.LEARNING
    assert AccountToken.objects.filter(purpose=TokenPurpose.VERIFY_EMAIL).count() == 1
    assert len(mail.outbox) == 1
    assert "example.test/fa/account/verify/?token=" in mail.outbox[0].body


def test_register_rejects_duplicate_email_with_409_email_taken(api, member):
    mail.outbox.clear()
    second = register(api, email=member.user.email)
    assert second.status_code == 409
    assert second.json()["code"] == "EMAIL_TAKEN"
    assert User.objects.filter(email="reader@example.com").count() == 1
    assert len(mail.outbox) == 0

    # Staff email is also rejected explicitly rather than returning a silent 202.
    cache.clear()
    User.objects.create_user(
        username="staff-owner",
        email="owner@example.com",
        password=STRONG,
        is_staff=True,
    )
    staff_attempt = register(api, email="OWNER@example.com")
    assert staff_attempt.status_code == 409
    assert staff_attempt.json()["code"] == "EMAIL_TAKEN"
    assert len(mail.outbox) == 0


def test_register_refuses_a_weak_password_without_creating_anything(api, db):
    response = register(api, password="short")

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "PASSWORD_WEAK"
    assert body["field_errors"]["password"]
    assert not Account.objects.exists()


def test_register_requires_consent(api, db):
    response = register(api, consent=False)

    assert response.status_code == 422
    assert response.json()["code"] == "CONSENT_REQUIRED"
    assert not Account.objects.exists()


def test_register_is_refused_when_registration_is_closed(api, db, settings):
    settings.MEMBER_REGISTRATION_OPEN = False

    response = register(api)

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
    assert not Account.objects.exists()


def test_register_answers_503_when_no_mail_host_is_configured(api, db, settings):
    settings.EMAIL_HOST = ""

    response = register(api)

    assert response.status_code == 503
    assert response.json()["code"] == "EMAIL_UNAVAILABLE"
    assert not Account.objects.exists()


def test_register_is_rate_limited_per_ip(api, db):
    for index in range(5):
        assert register(api, email=f"r{index}@example.com").status_code == 202

    response = register(api, email="r9@example.com")

    assert response.status_code == 429
    assert response.json()["code"] == "RATE_LIMITED"


def test_verify_email_activates_the_account_and_burns_the_token(api, db):
    register(api)
    account = Account.objects.get()
    raw = link_token(mail.outbox[0].body)

    response = post(api, "/api/account/verify-email", {"token": raw})

    assert response.status_code == 200
    assert response.json()["account"]["state"] == AccountState.ACTIVE
    account.refresh_from_db()
    assert account.email_verified is True
    # Single use.
    assert post(api, "/api/account/verify-email", {"token": raw}).status_code == 400


def test_verify_email_refuses_an_unknown_token(api, db):
    response = post(api, "/api/account/verify-email", {"token": "nope"})

    assert response.status_code == 400
    assert response.json()["code"] == "TOKEN_INVALID"


def test_only_the_hash_of_a_token_is_stored(api, db):
    register(api)
    raw = link_token(mail.outbox[0].body)

    stored = AccountToken.objects.get().token_hash

    assert raw not in stored
    assert stored == tokens.hash_token(raw)


def test_resend_verification_answers_the_same_for_an_unknown_address(api, member):
    known = post(api, "/api/account/verification/resend", {"email": "ghost@example.com"})
    unknown = post(api, "/api/account/verification/resend", {"email": member.user.email})

    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content


# ---------------------------------------------------------------------------
# Login
# ---------------------------------------------------------------------------


def test_login_succeeds_and_marks_the_session_as_a_member_session(api, member):
    response = post(api, "/api/account/login", {"email": member.user.email, "password": STRONG})

    assert response.status_code == 200
    assert response.json()["account"]["email"] == member.user.email
    assert api.session["member_session"] is True
    assert AuditLog.objects.filter(action="member.login").exists()


def test_login_refuses_a_wrong_password(api, member):
    response = post(api, "/api/account/login", {"email": member.user.email, "password": "wrong"})

    assert response.status_code == 401
    assert response.json()["code"] == "CREDENTIALS_INVALID"


def test_login_refuses_an_unverified_address(api, db):
    account = make_member(state=AccountState.PENDING)

    response = post(api, "/api/account/login", {"email": account.user.email, "password": STRONG})

    assert response.status_code == 403
    assert response.json()["code"] == "EMAIL_UNVERIFIED"


def test_login_refuses_a_suspended_account(api, member):
    Account.objects.filter(pk=member.pk).update(state=AccountState.SUSPENDED)

    response = post(api, "/api/account/login", {"email": member.user.email, "password": STRONG})

    assert response.status_code == 403
    assert response.json()["code"] == "ACCOUNT_SUSPENDED"


def test_login_without_a_csrf_token_is_refused(member):
    bare = Client(enforce_csrf_checks=True)

    response = post(bare, "/api/account/login", {"email": member.user.email, "password": STRONG})

    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"


def test_login_of_a_staff_user_without_a_member_account_says_nothing_specific(api, admin_user):
    response = post(
        api, "/api/account/login", {"email": admin_user.email, "password": "test-pass-123"}
    )

    assert response.status_code == 401
    assert response.json()["code"] == "CREDENTIALS_INVALID"


def test_login_is_rate_limited_per_email(api, member):
    for _ in range(5):
        post(api, "/api/account/login", {"email": member.user.email, "password": "wrong"})

    response = post(api, "/api/account/login", {"email": member.user.email, "password": STRONG})

    assert response.status_code == 429
    assert response.json()["code"] == "RATE_LIMITED"


def test_logout_ends_the_session(signed_in):
    response = post(signed_in, "/api/account/logout", {})

    assert response.status_code == 204
    assert signed_in.get("/api/account/me").status_code == 401


# ---------------------------------------------------------------------------
# Privilege boundary (membership contract §7)
# ---------------------------------------------------------------------------


def test_a_member_session_of_a_staff_user_cannot_reach_the_admin_api(api, admin_user):
    """The whole point of the boundary: the member path grants no staff rights."""
    account = Account.objects.create(user=admin_user, state=AccountState.ACTIVE)
    account.mark_verified()
    admin_user.set_password(STRONG)
    admin_user.save()

    sign_in(api, type("Holder", (), {"user": admin_user})())
    response = api.get("/api/v1/admin/auth/me")

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_a_member_session_is_redirected_away_from_staff_html(api, admin_user):
    account = Account.objects.create(user=admin_user, state=AccountState.ACTIVE)
    account.mark_verified()
    admin_user.set_password(STRONG)
    admin_user.save()
    sign_in(api, type("Holder", (), {"user": admin_user})())

    response = api.get("/staff/account/two-factor/")

    assert response.status_code == 302
    assert response["Location"].startswith("/staff/login/")


# ---------------------------------------------------------------------------
# Profile
# ---------------------------------------------------------------------------


def test_me_returns_the_account_memberships_and_learning_summary(signed_in):
    body = signed_in.get("/api/account/me").json()

    assert body["account"]["displayName"] == "Reader"
    assert body["memberships"] == [{"area": "learning", "role": "learner", "state": "active"}]
    assert {"enrollments": 0, "coursesCompleted": 0, "lessonsDone": 0}.items() <= body[
        "learning"
    ].items()


def test_me_requires_a_session(api):
    response = api.get("/api/account/me")

    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"


def test_patch_me_updates_the_editable_fields(signed_in, member):
    response = patch(
        signed_in,
        "/api/account/me",
        {
            "displayName": "تها",
            "handle": "reader-1",
            "locale": "en",
            "bio": "hi",
            "publicProfile": True,
        },
    )

    assert response.status_code == 200
    member.refresh_from_db()
    assert (member.display_name, member.handle, member.locale) == ("تها", "reader-1", "en")
    assert member.public_profile is True


def test_patch_me_refuses_an_unknown_field(signed_in):
    response = patch(signed_in, "/api/account/me", {"isStaff": True})

    assert response.status_code == 422
    assert response.json()["field_errors"] == {"isStaff": ["unknown"]}


def test_patch_me_refuses_a_handle_another_member_holds(signed_in, db):
    other = make_member(email="other@example.com")
    Account.objects.filter(pk=other.pk).update(handle="taken")

    response = patch(signed_in, "/api/account/me", {"handle": "taken"})

    assert response.status_code == 409
    assert response.json()["code"] == "HANDLE_TAKEN"


def test_a_member_cannot_make_themselves_staff_through_the_profile(signed_in, member):
    patch(signed_in, "/api/account/me", {"displayName": "x"})

    member.user.refresh_from_db()
    assert member.user.is_staff is False
    assert member.user.is_superuser is False


# ---------------------------------------------------------------------------
# Password and email
# ---------------------------------------------------------------------------


def test_password_change_keeps_this_session_and_drops_the_others(signed_in, member):
    other = Client()
    other.force_login(member.user)

    response = post(
        signed_in,
        "/api/account/password",
        {"currentPassword": STRONG, "newPassword": STRONGER},
    )

    assert response.status_code == 204
    member.user.refresh_from_db()
    assert member.user.check_password(STRONGER)
    assert signed_in.get("/api/account/me").status_code == 200
    assert other.get("/api/account/me").status_code == 401


def test_password_change_refuses_a_wrong_current_password(signed_in):
    response = post(
        signed_in, "/api/account/password", {"currentPassword": "wrong", "newPassword": STRONGER}
    )

    assert response.status_code == 403
    assert response.json()["code"] == "CREDENTIALS_INVALID"


def test_password_reset_answers_the_same_for_a_known_and_an_unknown_address(api, member):
    known = post(api, "/api/account/password/reset", {"email": member.user.email})
    unknown = post(api, "/api/account/password/reset", {"email": "ghost@example.com"})

    assert known.status_code == unknown.status_code == 202
    assert known.content == unknown.content
    assert len(mail.outbox) == 1


def test_password_reset_confirm_sets_the_password_and_drops_sessions(api, member):
    old = Client()
    old.force_login(member.user)
    post(api, "/api/account/password/reset", {"email": member.user.email})
    raw = link_token(mail.outbox[0].body)

    response = post(
        api, "/api/account/password/reset/confirm", {"token": raw, "newPassword": STRONGER}
    )

    assert response.status_code == 204
    member.user.refresh_from_db()
    assert member.user.check_password(STRONGER)
    assert old.get("/api/account/me").status_code == 401
    # Single use.
    assert post(
        api, "/api/account/password/reset/confirm", {"token": raw, "newPassword": STRONG}
    ).status_code == 400


def test_password_reset_confirm_refuses_a_weak_password(api, member):
    post(api, "/api/account/password/reset", {"email": member.user.email})
    raw = link_token(mail.outbox[0].body)

    response = post(
        api, "/api/account/password/reset/confirm", {"token": raw, "newPassword": "abc"}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "PASSWORD_WEAK"
    assert AccountToken.objects.get().used_at is None


def test_email_change_needs_the_password_and_confirms_from_the_new_address(signed_in, member):
    request = post(
        signed_in, "/api/account/email", {"password": STRONG, "email": "moved@example.com"}
    )
    assert request.status_code == 202
    assert mail.outbox[-1].to == ["moved@example.com"]
    raw = link_token(mail.outbox[-1].body)

    response = post(signed_in, "/api/account/email/confirm", {"token": raw})

    assert response.status_code == 200
    member.user.refresh_from_db()
    assert member.user.email == "moved@example.com"


def test_email_change_refuses_an_address_another_member_holds(signed_in, db):
    make_member(email="other@example.com")

    response = post(
        signed_in, "/api/account/email", {"password": STRONG, "email": "other@example.com"}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "EMAIL_TAKEN"


# ---------------------------------------------------------------------------
# Export and closure
# ---------------------------------------------------------------------------


def test_export_returns_everything_the_platform_holds(signed_in):
    body = signed_in.get("/api/account/export").json()

    assert set(body) == {
        "account",
        "memberships",
        "enrollments",
        "lessonCompletions",
        "groups",
        "entitlements",
        "creditWallet",
        "creditLedger",
        "rewardPoints",
        "rewardPointLedger",
        "personalPromoCodes",
        "referrals",
        "progress",
    }
    assert "password" not in json.dumps(body)


def test_close_anonymizes_the_account_and_signs_out(signed_in, member):
    response = post(signed_in, "/api/account/close", {"password": STRONG, "confirm": True})

    assert response.status_code == 204
    member.refresh_from_db()
    member.user.refresh_from_db()
    assert member.state == AccountState.CLOSED
    assert member.user.email == f"closed+{member.pk}@invalid"
    assert member.display_name == ""
    assert member.user.has_usable_password() is False
    assert not MemberProgress.objects.filter(account=member).exists()
    assert signed_in.get("/api/account/me").status_code == 401


def test_close_requires_an_explicit_confirmation(signed_in, member):
    response = post(signed_in, "/api/account/close", {"password": STRONG})

    assert response.status_code == 422
    member.refresh_from_db()
    assert member.state == AccountState.ACTIVE


def test_a_closed_account_cannot_sign_in_again(api, member):
    sign_in(api, member)
    closed = post(api, "/api/account/close", {"password": STRONG, "confirm": True})
    assert closed.status_code == 204
    cache.clear()

    response = post(api, "/api/account/login", {"email": "reader@example.com", "password": STRONG})

    assert response.status_code == 401


def test_member_audit_rows_carry_no_personal_data(signed_in, member):
    rows = AuditLog.objects.filter(action__startswith="member.")

    assert rows.exists()
    for row in rows:
        assert member.user.email not in row.detail
        assert "Reader" not in row.detail


def test_a_failed_verification_mail_leaves_no_half_made_account(api, db, monkeypatch):
    """The 503 says nothing was created, so nothing may survive it."""
    from apps.membership import mailer

    def explode(*args, **kwargs):
        raise OSError("smtp down")

    monkeypatch.setattr(mailer, "send_mail", explode)

    response = register(api)

    assert response.status_code == 503
    assert response.json()["code"] == "EMAIL_UNAVAILABLE"
    assert not Account.objects.exists()
    assert not User.objects.filter(email="reader@example.com").exists()
    assert not AccountToken.objects.exists()
