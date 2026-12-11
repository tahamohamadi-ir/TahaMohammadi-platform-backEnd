"""Tests for apps.growth: promos, invites, referrals, server-verified points & rewards."""

from __future__ import annotations

import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import Client

from apps.access.evaluator import evaluate_access, grant_entitlement
from apps.access.models import AccessMode, AccessPolicy, MemberGroup, TargetType
from apps.content.models import Course, Lesson, LifecycleStatus
from apps.credits.services import get_or_create_wallet
from apps.growth.models import (
    DiscountType,
    PointEventType,
    PointRule,
    PromoCode,
    PromoKind,
    RewardCatalogItem,
    RewardKind,
)
from apps.growth.services import (
    adjust_points,
    get_or_create_point_wallet,
    get_or_create_referral_code,
)
from apps.membership.models import Account, AccountState, MemberProgress, Membership, MembershipArea
from apps.membership.projection import project_account
from apps.security.models import AuditLog

User = get_user_model()
STRONG = "correct-horse-battery-7"


@pytest.fixture(autouse=True)
def _env(settings):
    settings.EMAIL_HOST = "smtp.example.com"
    settings.MEMBER_ACCOUNT_BASE_URL = "https://example.test"
    settings.MEMBER_REGISTRATION_OPEN = True
    cache.clear()
    yield
    cache.clear()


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


def _make_member(email="g1@example.com") -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(
        user=user, state=AccountState.ACTIVE, display_name="Member", locale="fa"
    )
    account.mark_verified()
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
    MemberProgress.objects.create(account=account, data={"v": 2})
    return account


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


def _link_token(body: str) -> str:
    match = re.search(r"token=([A-Za-z0-9_\-]+)", body)
    assert match, body
    return match.group(1)


def test_signup_with_referral_and_invite_code_rewards_on_verify(db):
    referrer = _make_member("referrer@example.com")
    ref_code = get_or_create_referral_code(referrer).code

    cohort = MemberGroup.objects.create(slug="vip-cohort", name_fa="گروه ویژه")
    grant_entitlement(group=cohort, scope_type=TargetType.COURSE, scope_key="vip-course")
    AccessPolicy.objects.create(
        target_type=TargetType.COURSE, target_key="vip-course", access_mode=AccessMode.ENTITLED
    )
    PromoCode.objects.create(
        code="INVITE-VIP",
        kind=PromoKind.INVITE,
        grant_group=cohort,
        credit_amount=15,
        max_uses_total=5,
    )

    api = Client(enforce_csrf_checks=True)
    api.defaults["HTTP_X_CSRFTOKEN"] = api.get("/api/account/csrf").json()["csrfToken"]
    res = api.post(
        "/api/account/register",
        data=json.dumps(
            {
                "email": "invited@example.com",
                "password": STRONG,
                "displayName": "Invited",
                "locale": "fa",
                "consent": True,
                "referralCode": ref_code,
                "inviteCode": "INVITE-VIP",
            }
        ),
        content_type="application/json",
    )
    assert res.status_code == 202
    assert len(mail.outbox) == 1
    # Before email verify: referrer wallet must still be empty (0)
    assert get_or_create_wallet(referrer).total_balance == 0

    token = _link_token(mail.outbox[0].body)
    ver_res = api.post(
        "/api/account/verify-email",
        data=json.dumps({"token": token}),
        content_type="application/json",
    )
    assert ver_res.status_code == 200
    invited = Account.objects.get(user__email="invited@example.com")

    # Referrer: 20 credits + 100 pts; invited: 15 (invite) + 20 (referral) = 35 credits + 50 pts
    assert get_or_create_wallet(referrer).total_balance == 20
    assert get_or_create_point_wallet(referrer).balance_cached == 100
    assert get_or_create_wallet(invited).total_balance == 35
    assert get_or_create_point_wallet(invited).balance_cached == 50
    assert evaluate_access(invited, TargetType.COURSE, "vip-course").allowed is True


def test_server_verified_points_anti_cheat_and_idempotency(db):
    acc = _make_member("anticheat@example.com")
    course = Course.objects.create(
        locale="fa", slug="linalg", title="جبر", status=LifecycleStatus.PUBLISHED
    )
    lesson = Lesson.objects.create(
        course=course,
        locale="fa",
        slug="vectors",
        title="بردارها",
        position=1,
        status=LifecycleStatus.PUBLISHED,
    )
    PointRule.objects.update_or_create(
        event_type=PointEventType.LESSON_COMPLETED,
        defaults={
            "title_fa": "تکمیل درس",
            "title_en": "Lesson",
            "points_awarded": 10,
            "is_active": True,
        },
    )
    PointRule.objects.update_or_create(
        event_type=PointEventType.COURSE_COMPLETED,
        defaults={
            "title_fa": "تکمیل دوره",
            "title_en": "Course",
            "points_awarded": 150,
            "is_active": True,
        },
    )

    client = _member_client(acc)
    # 1. Client tries to inflate XP with no completed lessons -> 0 reward points minted!
    res = client.put(
        "/api/account/progress",
        data=json.dumps({"rev": 1, "data": {"v": 2, "lessons": {}, "game": {"xp": 99999}}}),
        content_type="application/json",
    )
    assert res.status_code == 200
    assert get_or_create_point_wallet(acc).balance_cached == 0

    # 2. Client marks the real lesson done -> gets 10 (lesson) + 150 (only lesson in course) = 160
    res2 = client.put(
        "/api/account/progress",
        data=json.dumps(
            {
                "rev": 2,
                "data": {
                    "v": 2,
                    "lessons": {f"{course.slug}/{lesson.slug}": {"seen": [1], "done": True}},
                    "game": {"xp": 99999},
                },
            }
        ),
        content_type="application/json",
    )
    assert res2.status_code == 200
    assert get_or_create_point_wallet(acc).balance_cached == 160

    # 3. Replaying projection must never double-award points
    project_account(acc)
    project_account(acc)
    assert get_or_create_point_wallet(acc).balance_cached == 160


def test_reward_catalog_redeem_personal_discount_and_isolation(db):
    owner = _make_member("winner@example.com")
    other = _make_member("other@example.com")
    adjust_points(
        owner,
        delta=250,
        event_type=PointEventType.ADMIN_GRANT,
        idempotency_key="seed-250",
        note="Seed",
    )
    RewardCatalogItem.objects.create(
        slug="off-20",
        title_fa="کد تخفیف ۲۰٪",
        title_en="20% Off Discount",
        points_cost=200,
        reward_kind=RewardKind.PERSONAL_DISCOUNT,
        config={
            "discount_type": DiscountType.PERCENT,
            "discount_value": 20,
            "max_discount_amount": 50000,
        },
        is_active=True,
    )

    c_owner = _member_client(owner)
    res_redeem = c_owner.post(
        "/api/account/rewards/off-20/redeem", data="{}", content_type="application/json"
    )
    assert res_redeem.status_code == 200
    body = res_redeem.json()
    assert body["wallet"]["balance"] == 50
    personal_code = body["redemption"]["issuedCode"]
    assert personal_code

    # Owner can preview and see it under /api/account/promos/mine
    res_mine = c_owner.get("/api/account/promos/mine")
    assert res_mine.status_code == 200
    assert res_mine.json()["items"][0]["code"] == personal_code

    res_val_ok = c_owner.post(
        "/api/account/promos/validate",
        data=json.dumps({"code": personal_code, "orderAmount": 100000}),
        content_type="application/json",
    )
    assert res_val_ok.status_code == 200
    assert res_val_ok.json()["discountAmount"] == 20000
    assert res_val_ok.json()["finalAmount"] == 80000

    # Another account cannot validate or use someone else's personal code
    c_other = _member_client(other)
    res_val_no = c_other.post(
        "/api/account/promos/validate",
        data=json.dumps({"code": personal_code, "orderAmount": 100000}),
        content_type="application/json",
    )
    assert res_val_no.status_code == 422
    assert res_val_no.json()["code"] == "PROMO_NOT_APPLICABLE"


def test_admin_bulk_promos_referrals_and_member_boundary(db, staff):
    acc = _make_member("bulk@example.com")
    res_bulk = staff.post(
        "/api/v1/admin/promotions/codes/bulk",
        data=json.dumps(
            {
                "prefix": "FALL-",
                "count": 3,
                "kind": "credit_voucher",
                "creditAmount": 25,
                "maxUsesTotal": 1,
            }
        ),
        content_type="application/json",
    )
    assert res_bulk.status_code == 201
    codes = [item["code"] for item in res_bulk.json()["items"]]
    assert len(codes) == 3
    assert all(c.startswith("FALL-") for c in codes)
    assert AuditLog.objects.filter(action="growth.promo_bulk_create").exists()

    # Member redeems one generated voucher
    m_client = _member_client(acc)
    res_red = m_client.post(
        "/api/account/promos/redeem",
        data=json.dumps({"code": codes[0]}),
        content_type="application/json",
    )
    assert res_red.status_code == 200
    assert res_red.json()["redemption"]["grantedCredits"] == 25
    assert get_or_create_wallet(acc).available_balance == 25

    # Member cannot reach admin growth routes
    assert m_client.get("/api/v1/admin/promotions/codes").status_code == 403
