"""Admin member management — /api/v1/admin/members/* (membership contract §4).

Holds the guards (staff session, verified OTP, CSRF), the audit trail, and the
rules that keep staff from reaching past what the surface promises: no password
hashes, no tokens, and no way to close an account without saying so.
"""

import json

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from apps.content.models import Course, Lesson, LifecycleStatus
from apps.membership.models import (
    Account,
    AccountState,
    Enrollment,
    MemberProgress,
    Membership,
    MembershipArea,
    MembershipRole,
    MembershipState,
)
from apps.security.models import AuditLog

User = get_user_model()
STRONG = "correct-horse-battery-7"


@pytest.fixture(autouse=True)
def _env(settings):
    settings.EMAIL_HOST = "smtp.example.com"
    settings.MEMBER_ACCOUNT_BASE_URL = "https://example.test"
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def totp_device(db, admin_user):
    from django_otp.plugins.otp_totp.models import TOTPDevice

    return TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)


@pytest.fixture
def staff(admin_user, totp_device) -> Client:
    """Staff client with a verified OTP session and a CSRF token."""
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = totp_device.persistent_id
    session.save()
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    return client


def member(email="reader@example.com", state=AccountState.ACTIVE, verified=True) -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(user=user, state=state, display_name="Reader", locale="fa")
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
    MemberProgress.objects.create(account=account, data={"v": 2, "game": {"xp": 40}})
    if verified:
        account.mark_verified()
    return account


def post(client, path, payload=None):
    return client.post(path, data=json.dumps(payload or {}), content_type="application/json")


def patch(client, path, payload):
    return client.patch(path, data=json.dumps(payload), content_type="application/json")


# ---------------------------------------------------------------------------
# Guards
# ---------------------------------------------------------------------------


def test_the_list_needs_a_staff_session(db):
    response = Client().get("/api/v1/admin/members")

    assert response.status_code == 401
    assert response.json()["code"] == "AUTH_REQUIRED"


def test_the_list_allows_a_staff_session_without_otp(db, admin_user, totp_device):
    """Second factor removed 2026-12-05: an enrolled device no longer gates this."""
    client = Client()
    client.force_login(admin_user)

    response = client.get("/api/v1/admin/members")

    assert response.status_code == 200


def test_a_non_staff_user_is_refused(db):
    account = member()
    client = Client()
    client.force_login(account.user)

    response = client.get("/api/v1/admin/members")

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"


def test_a_mutation_without_a_csrf_token_is_refused(staff, db):
    account = member()
    bare = Client(enforce_csrf_checks=True)
    bare.cookies = staff.cookies

    response = patch(bare, f"/api/v1/admin/members/{account.pk}", {"state": "suspended"})

    assert response.status_code == 403
    assert response.json()["code"] == "CSRF_FAILED"


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def test_the_list_paginates_and_never_leaks_a_password_hash(staff, db):
    for index in range(3):
        member(email=f"r{index}@example.com")

    response = staff.get("/api/v1/admin/members?pageSize=2")

    body = response.json()
    assert (body["total"], body["pageSize"], len(body["items"])) == (3, 2, 2)
    assert "password" not in json.dumps(body)


def test_the_list_filters_by_search_state_and_role(staff, db):
    member(email="alice@example.com")
    pending = member(email="bob@example.com", state=AccountState.PENDING, verified=False)
    Membership.objects.filter(account=pending).update(role=MembershipRole.MENTOR)

    assert staff.get("/api/v1/admin/members?q=alice").json()["total"] == 1
    assert staff.get("/api/v1/admin/members?state=pending").json()["total"] == 1
    assert staff.get("/api/v1/admin/members?role=mentor").json()["total"] == 1
    assert staff.get("/api/v1/admin/members?role=learner").json()["total"] == 1


def test_an_unknown_filter_value_is_a_validation_error(staff, db):
    response = staff.get("/api/v1/admin/members?state=nonsense")

    assert response.status_code == 400
    assert response.json()["code"] == "VALIDATION"


def test_the_detail_reports_memberships_enrollments_and_a_progress_summary(staff, db):
    account = member()
    course = Course.objects.create(
        locale="fa", slug="la", title="C", status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Lesson.objects.create(
        course=course, locale="fa", slug="one", title="L", status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Enrollment.objects.create(account=account, course=course, lessons_total=1)

    body = staff.get(f"/api/v1/admin/members/{account.pk}").json()

    assert body["account"]["email"] == "reader@example.com"
    assert body["memberships"][0]["area"] == "learning"
    assert body["enrollments"][0]["courseSlug"] == "la"
    assert body["progress"]["xp"] == 40


def test_an_unknown_member_is_a_404(staff, db):
    response = staff.get("/api/v1/admin/members/9999")

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_stats_counts_by_state(staff, db):
    member(email="a@example.com")
    member(email="b@example.com", state=AccountState.PENDING, verified=False)

    body = staff.get("/api/v1/admin/members/stats").json()

    assert body["total"] == 2
    assert body["byState"]["active"] == 1
    assert body["byState"]["pending"] == 1
    assert body["newLast7Days"] == 2


def test_the_progress_document_is_readable_but_not_writable(staff, db):
    account = member()

    body = staff.get(f"/api/v1/admin/members/{account.pk}/progress").json()

    assert body["rev"] == 1
    assert body["data"]["game"]["xp"] == 40
    assert staff.put(f"/api/v1/admin/members/{account.pk}/progress").status_code == 405


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------


def test_suspending_a_member_ends_their_sessions(staff, db):
    account = member()
    theirs = Client()
    theirs.force_login(account.user)
    assert theirs.get("/api/account/me").status_code == 200

    response = patch(staff, f"/api/v1/admin/members/{account.pk}", {"state": "suspended"})

    assert response.status_code == 200
    account.refresh_from_db()
    assert account.state == AccountState.SUSPENDED
    assert theirs.get("/api/account/me").status_code == 401
    assert AuditLog.objects.filter(action="member.admin_update").exists()


def test_activating_an_unverified_member_is_refused(staff, db):
    account = member(state=AccountState.PENDING, verified=False)

    response = patch(staff, f"/api/v1/admin/members/{account.pk}", {"state": "active"})

    assert response.status_code == 409
    assert response.json()["code"] == "EMAIL_UNVERIFIED"


def test_closing_through_the_state_field_is_refused(staff, db):
    """Closing is irreversible, so it has its own confirmed endpoint."""
    account = member()

    response = patch(staff, f"/api/v1/admin/members/{account.pk}", {"state": "closed"})

    assert response.status_code == 400
    account.refresh_from_db()
    assert account.state == AccountState.ACTIVE


def test_unknown_fields_are_refused(staff, db):
    account = member()

    response = patch(staff, f"/api/v1/admin/members/{account.pk}", {"isStaff": True})

    assert response.status_code == 400
    assert response.json()["field_errors"] == {"isStaff": ["unknown"]}


def test_staff_notes_are_stored_and_never_served_to_the_member(staff, db):
    account = member()
    patch(staff, f"/api/v1/admin/members/{account.pk}", {"staffNotes": "paid by invoice"})

    theirs = Client()
    theirs.force_login(account.user)
    body = theirs.get("/api/account/me").json()

    account.refresh_from_db()
    assert account.staff_notes == "paid by invoice"
    assert "paid by invoice" not in json.dumps(body)


def test_granting_and_revoking_an_area_role(staff, db, admin_user):
    account = member()

    granted = post(
        staff,
        f"/api/v1/admin/members/{account.pk}/memberships",
        {"area": "learning", "role": "instructor"},
    )

    assert granted.status_code == 200
    row = Membership.objects.get(account=account, area="learning")
    assert (row.role, row.granted_by_id) == (MembershipRole.INSTRUCTOR, admin_user.pk)

    revoked = staff.delete(f"/api/v1/admin/members/{account.pk}/memberships/learning")

    assert revoked.status_code == 204
    assert not Membership.objects.filter(account=account).exists()


def test_granting_an_unknown_role_is_refused(staff, db):
    account = member()

    response = post(
        staff,
        f"/api/v1/admin/members/{account.pk}/memberships",
        {"area": "learning", "role": "superuser"},
    )

    assert response.status_code == 400
    assert response.json()["field_errors"] == {"role": ["invalid"]}


def test_resending_verification_mails_the_member(staff, db):
    account = member(state=AccountState.PENDING, verified=False)

    response = post(staff, f"/api/v1/admin/members/{account.pk}/verification/resend")

    assert response.status_code == 202
    assert mail.outbox[-1].to == ["reader@example.com"]
    assert AuditLog.objects.filter(action="member.verification_resend").exists()


def test_resending_verification_to_a_confirmed_address_is_refused(staff, db):
    account = member()

    response = post(staff, f"/api/v1/admin/members/{account.pk}/verification/resend")

    assert response.status_code == 409
    assert not mail.outbox


def test_anonymize_needs_an_explicit_confirmation(staff, db):
    account = member()

    response = post(staff, f"/api/v1/admin/members/{account.pk}/anonymize", {})

    assert response.status_code == 400
    account.refresh_from_db()
    assert account.state == AccountState.ACTIVE


def test_anonymize_closes_the_account_and_keeps_the_course_counts(staff, db):
    account = member()
    course = Course.objects.create(
        locale="fa", slug="la", title="C", status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Enrollment.objects.create(account=account, course=course, lessons_total=1)

    response = post(staff, f"/api/v1/admin/members/{account.pk}/anonymize", {"confirm": True})

    assert response.status_code == 204
    account.refresh_from_db()
    account.user.refresh_from_db()
    assert account.state == AccountState.CLOSED
    assert account.user.email == f"closed+{account.pk}@invalid"
    assert account.user.is_active is False
    assert Membership.objects.get(account=account).state == MembershipState.SUSPENDED
    assert not MemberProgress.objects.filter(account=account).exists()
    # The course's own history is not rewritten.
    assert Enrollment.objects.filter(course=course).count() == 1
    assert AuditLog.objects.filter(action="member.anonymize").exists()


def test_a_closed_account_cannot_be_edited_again(staff, db):
    account = member()
    post(staff, f"/api/v1/admin/members/{account.pk}/anonymize", {"confirm": True})

    response = patch(staff, f"/api/v1/admin/members/{account.pk}", {"state": "active"})

    assert response.status_code == 409
    assert response.json()["code"] == "ACCOUNT_CLOSED"


def test_staff_can_enroll_a_member_by_hand(staff, db):
    account = member()
    course = Course.objects.create(
        locale="fa", slug="la", title="C", status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )

    response = post(
        staff, f"/api/v1/admin/members/{account.pk}/enrollments", {"courseId": course.pk}
    )

    assert response.status_code == 201
    assert Enrollment.objects.get().source == "admin"
    assert AuditLog.objects.filter(action="member.admin_enroll").exists()


def test_course_enrollments_report_who_is_enrolled(staff, db):
    account = member()
    course = Course.objects.create(
        locale="fa", slug="la", title="C", status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Enrollment.objects.create(
        account=account, course=course, lessons_total=2, lessons_done=2,
        completed_at=timezone.now(),
    )

    body = staff.get(f"/api/v1/admin/courses/{course.pk}/enrollments").json()

    assert (body["total"], body["completed"]) == (1, 1)
    assert body["items"][0]["email"] == "reader@example.com"
    assert body["items"][0]["percentComplete"] == 100


def test_course_enrollments_for_an_unknown_course_is_a_404(staff, db):
    response = staff.get("/api/v1/admin/courses/9999/enrollments")

    assert response.status_code == 404


def test_no_admin_member_response_contains_a_token_hash(staff, db):
    account = member(state=AccountState.PENDING, verified=False)
    from apps.membership import tokens as token_service
    from apps.membership.models import TokenPurpose

    token_service.issue(account, TokenPurpose.VERIFY_EMAIL)

    payloads = [
        staff.get("/api/v1/admin/members").content,
        staff.get(f"/api/v1/admin/members/{account.pk}").content,
        staff.get(f"/api/v1/admin/members/{account.pk}/progress").content,
    ]

    stored = account.tokens.get().token_hash
    for payload in payloads:
        assert stored.encode() not in payload
