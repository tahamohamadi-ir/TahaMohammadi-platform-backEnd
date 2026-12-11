"""Tests for apps.access policies, inheritance, plans, cohorts and entitlements."""

from __future__ import annotations

import datetime
import json

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from apps.access.evaluator import (
    QuotaExhaustedError,
    consume_entitlement_quota,
    evaluate_access,
    grant_entitlement,
)
from apps.access.models import (
    AccessMode,
    AccessPolicy,
    EntitlementSource,
    MemberGroup,
    MemberGroupMembership,
    Plan,
    TargetType,
)
from apps.content.models import Chapter, Course, Lesson, LifecycleStatus
from apps.membership.models import Account, AccountState, Membership, MembershipArea
from apps.security.models import AuditLog

User = get_user_model()
STRONG = "correct-horse-battery-7"


def _make_member(email="learner@example.com") -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(
        user=user, state=AccountState.ACTIVE, display_name="Learner", locale="fa"
    )
    account.mark_verified()
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
    return account


@pytest.fixture
def staff(db, admin_user) -> Client:
    from django_otp.plugins.otp_totp.models import TOTPDevice

    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session.save()
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    return client


def _member_client(account: Account) -> Client:
    client = Client(enforce_csrf_checks=True)
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/account/csrf").json()["csrfToken"]
    res = client.post(
        "/api/account/login",
        data=json.dumps({"email": account.user.email, "password": STRONG}),
        content_type="application/json",
    )
    assert res.status_code == 200
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/account/csrf").json()["csrfToken"]
    return client


def test_hierarchical_inheritance_and_public_override(db):
    AccessPolicy.objects.create(
        target_type=TargetType.COURSE,
        target_key="calculus",
        access_mode=AccessMode.ENTITLED,
    )
    AccessPolicy.objects.create(
        target_type=TargetType.LESSON,
        target_key="calculus/intro",
        access_mode=AccessMode.PUBLIC,
    )

    # Unauthenticated visitor
    d_free = evaluate_access(
        None, TargetType.LESSON, "calculus/intro", chapter_key="calculus/ch-1"
    )
    d_paid = evaluate_access(
        None, TargetType.LESSON, "calculus/limits", chapter_key="calculus/ch-1"
    )
    d_unconfigured = evaluate_access(None, TargetType.COURSE, "linear-algebra")

    assert d_free.allowed is True
    assert d_free.inherited_from == "self"
    assert d_paid.allowed is False
    assert d_paid.access_mode == AccessMode.ENTITLED
    assert d_paid.inherited_from == "course"
    assert d_paid.reason == "auth_required"
    assert d_unconfigured.allowed is True
    assert d_unconfigured.inherited_from == "default"


def test_cohort_group_and_plan_entitlements(db):
    acc_in = _make_member("incohort@example.com")
    acc_out = _make_member("outside@example.com")

    AccessPolicy.objects.create(
        target_type=TargetType.COURSE,
        target_key="ml-course",
        access_mode=AccessMode.ENTITLED,
    )
    plan = Plan.objects.create(
        slug="ml-pro",
        title_fa="پکیج یادگیری ماشین",
        title_en="ML Pro",
        included_scopes=[{"targetType": "course", "targetKey": "ml-course"}],
    )
    cohort = MemberGroup.objects.create(
        slug="fall-1405", name_fa="کلاس پاییز", name_en="Fall Cohort"
    )
    MemberGroupMembership.objects.create(group=cohort, account=acc_in)
    grant_entitlement(group=cohort, plan=plan, scope_type="plan", scope_key=plan.slug)

    assert evaluate_access(acc_in, TargetType.LESSON, "ml-course/lesson-1").allowed is True
    assert evaluate_access(acc_out, TargetType.LESSON, "ml-course/lesson-1").allowed is False

    # Direct expiry & revocation checks
    ent = grant_entitlement(
        account=acc_out,
        scope_type=TargetType.COURSE,
        scope_key="ml-course",
        source=EntitlementSource.ADMIN,
        expires_at=timezone.now() + datetime.timedelta(days=5),
    )
    assert evaluate_access(acc_out, TargetType.COURSE, "ml-course").allowed is True
    ent.revoked_at = timezone.now()
    ent.save(update_fields=["revoked_at"])
    assert evaluate_access(acc_out, TargetType.COURSE, "ml-course").allowed is False


def test_mentoring_quota_consumption_and_exhaustion(db):
    acc = _make_member("mentee@example.com")
    AccessPolicy.objects.create(
        target_type=TargetType.SERVICE,
        target_key="mentoring.1on1",
        access_mode=AccessMode.ENTITLED,
    )
    ent = grant_entitlement(
        account=acc,
        scope_type=TargetType.SERVICE,
        scope_key="mentoring.1on1",
        quota_total=2,
    )

    d1 = evaluate_access(acc, TargetType.SERVICE, "mentoring.1on1")
    assert d1.allowed is True
    assert d1.quota_remaining == 2

    consume_entitlement_quota(ent.pk, 1)
    consume_entitlement_quota(ent.pk, 1)

    d2 = evaluate_access(acc, TargetType.SERVICE, "mentoring.1on1")
    assert d2.allowed is False
    assert d2.reason == "quota_exhausted"
    assert d2.quota_remaining == 0

    with pytest.raises(QuotaExhaustedError):
        consume_entitlement_quota(ent.pk, 1)


def test_batch_evaluate_and_public_account_endpoints(db):
    acc = _make_member("api-user@example.com")
    AccessPolicy.objects.create(
        target_type=TargetType.TOOL,
        target_key="stt",
        access_mode=AccessMode.CREDIT_GATED,
        credit_cost=5,
    )
    grant_entitlement(
        account=acc,
        scope_type=TargetType.COURSE,
        scope_key="calculus",
        reason="Early access",
    )

    client = _member_client(acc)
    res_ent = client.get("/api/account/entitlements")
    assert res_ent.status_code == 200
    assert res_ent.headers["Cache-Control"] == "no-store"
    assert len(res_ent.json()["entitlements"]) == 1

    res_chk = client.post(
        "/api/account/access/check",
        data=json.dumps(
            {
                "targets": [
                    {"targetType": "course", "targetKey": "calculus"},
                    {"targetType": "feature", "targetKey": "stt.transcribe.hq"},
                ]
            }
        ),
        content_type="application/json",
    )
    assert res_chk.status_code == 200
    decisions = res_chk.json()["decisions"]
    assert len(decisions) == 2
    assert decisions[0]["allowed"] is True
    assert decisions[1]["allowed"] is False
    assert decisions[1]["reason"] == "credit_required"
    assert decisions[1]["creditCost"] == 5

    # Member session must still be refused by admin access endpoints
    res_admin = client.get("/api/v1/admin/access/policies")
    assert res_admin.status_code == 403


def test_admin_access_tree_plans_groups_and_audit(staff, db):
    acc = _make_member("admin-target@example.com")
    course = Course.objects.create(
        locale="fa",
        slug="stat-101",
        title="آمار",
        status=LifecycleStatus.PUBLISHED,
    )
    chap = Chapter.objects.create(course=course, slug="ch1", title="فصل اول", position=1)
    Lesson.objects.create(
        course=course,
        chapter=chap,
        locale="fa",
        slug="l1",
        title="درس ۱",
        position=1,
        status=LifecycleStatus.PUBLISHED,
    )

    res_pol = staff.post(
        "/api/v1/admin/access/policies",
        data=json.dumps(
            {
                "targetType": "course",
                "targetKey": "stat-101",
                "accessMode": "entitled",
            }
        ),
        content_type="application/json",
    )
    assert res_pol.status_code == 200

    res_tree = staff.get("/api/v1/admin/access/tree?courseSlug=stat-101")
    assert res_tree.status_code == 200
    tree = res_tree.json()
    assert tree["courses"][0]["effectiveMode"] == "entitled"
    assert tree["courses"][0]["chapters"][0]["lessons"][0]["inheritedFrom"] == "course"

    res_ent = staff.post(
        f"/api/v1/admin/members/{acc.pk}/entitlements",
        data=json.dumps({"scopeType": "course", "scopeKey": "stat-101", "reason": "Scholarship"}),
        content_type="application/json",
    )
    assert res_ent.status_code == 201
    ent_id = res_ent.json()["entitlement"]["id"]

    res_del = staff.delete(f"/api/v1/admin/members/{acc.pk}/entitlements/{ent_id}")
    assert res_del.status_code == 204
    assert AuditLog.objects.filter(action="member.entitlement_grant").exists()
    assert AuditLog.objects.filter(action="member.entitlement_revoke").exists()
