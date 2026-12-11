"""Tests for extended member profiles, avatar upload/stripping, progress detail & export."""

from __future__ import annotations

import json
import struct
import zlib

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client

from apps.access.evaluator import grant_entitlement
from apps.access.models import MemberGroup, TargetType
from apps.content.models import Chapter, Course, Lesson, LifecycleStatus
from apps.credits.models import CreditBucket, CreditLedgerEntry, LedgerEntryType
from apps.credits.services import credit_wallet
from apps.growth.models import PointEventType
from apps.growth.services import adjust_points, get_or_create_referral_code
from apps.membership.models import Account, AccountState, MemberProgress, Membership, MembershipArea
from apps.membership.projection import project_account
from apps.security.models import AuditLog

User = get_user_model()
STRONG = "correct-horse-battery-7"


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _sample_png_with_text() -> bytes:
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00\xff\x00\x00")
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"tEXt", b"Software\x00SecretCameraEXIF")
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


@pytest.fixture(autouse=True)
def _env(settings, tmp_path):
    settings.EMAIL_HOST = "smtp.example.com"
    settings.MEDIA_ROOT = tmp_path / "media"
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


def _make_member(email="prof@example.com", state=AccountState.ACTIVE, verified=True) -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(
        user=user,
        state=state,
        display_name="Sara",
        handle="sara-k",
        bio="CS learner",
        locale="fa",
    )
    if verified:
        account.mark_verified()
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
    MemberProgress.objects.create(
        account=account, data={"v": 2, "game": {"xp": 120, "streak": {"current": 4}}}
    )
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


def test_avatar_upload_sanitizes_metadata_and_delete(db):
    acc = _make_member("avatar@example.com")
    client = _member_client(acc)

    bad = SimpleUploadedFile("hack.png", b"<script>alert(1)</script>", content_type="image/png")
    res_bad = client.post("/api/account/avatar", {"file": bad})
    assert res_bad.status_code == 422
    assert res_bad.json()["code"] == "INVALID_AVATAR"

    good = SimpleUploadedFile("me.png", _sample_png_with_text(), content_type="image/png")
    res_ok = client.post("/api/account/avatar", {"file": good})
    assert res_ok.status_code == 200
    avatar_url = res_ok.json()["account"]["avatarUrl"]
    assert avatar_url and avatar_url.startswith("/media/")

    acc.refresh_from_db()
    assert acc.avatar is not None
    stored_bytes = acc.avatar.file.read()
    assert b"SecretCameraEXIF" not in stored_bytes
    assert b"tEXt" not in stored_bytes

    res_del = client.delete("/api/account/avatar")
    assert res_del.status_code == 200
    assert res_del.json()["account"]["avatarUrl"] is None


def test_enriched_me_progress_detail_and_public_profile(db):
    acc = _make_member("detail@example.com")
    course = Course.objects.create(
        locale="fa", slug="calculus", title="حسابان", status=LifecycleStatus.PUBLISHED
    )
    chap = Chapter.objects.create(course=course, slug="ch1", title="فصل ۱", position=1)
    l1 = Lesson.objects.create(
        course=course,
        chapter=chap,
        locale="fa",
        slug="l1",
        title="حد",
        position=1,
        status=LifecycleStatus.PUBLISHED,
    )
    Lesson.objects.create(
        course=course,
        chapter=chap,
        locale="fa",
        slug="l2",
        title="مشتق",
        position=2,
        status=LifecycleStatus.PUBLISHED,
    )
    MemberProgress.objects.filter(account=acc).update(
        data={
            "v": 2,
            "lessons": {
                f"{course.slug}/{l1.slug}": {
                    "seen": [1],
                    "done": True,
                    "quiz": {"q1": {"ok": True, "tries": 1, "at": 1733800000000}},
                }
            },
            "game": {"xp": 120, "streak": {"current": 4}},
        }
    )
    project_account(acc)
    credit_wallet(
        acc,
        amount=30,
        entry_type=LedgerEntryType.PROMO,
        idempotency_key="p-30",
        bucket=CreditBucket.PROMO,
    )
    adjust_points(
        acc, delta=75, event_type=PointEventType.ADMIN_GRANT, idempotency_key="pt-75", note="bonus"
    )

    client = _member_client(acc)
    me_res = client.get("/api/account/me")
    assert me_res.status_code == 200
    me = me_res.json()
    assert me["learning"]["xp"] == 120
    assert me["learning"]["streak"] == 4
    assert me["learning"]["continueLesson"]["lessonSlug"] == "l2"
    assert me["learning"]["continueLesson"]["href"] == "/fa/education/calculus/lessons/l2/"
    assert me["credits"]["available"] == 30
    assert me["rewards"]["points"] >= 75

    det_res = client.get("/api/account/learning/progress-detail")
    assert det_res.status_code == 200
    assert det_res.json()["courses"][0]["completedLessons"][0]["quizCorrect"] == 1

    # Public profile is 404 while opt-in is false
    anon = Client()
    assert anon.get("/api/members/sara-k").status_code == 404

    acc.public_profile = True
    acc.save(update_fields=["public_profile"])
    pub_res = anon.get("/api/members/sara-k")
    assert pub_res.status_code == 200
    profile = pub_res.json()["profile"]
    assert profile["displayName"] == "Sara"
    assert "email" not in profile
    assert "credits" not in profile


def test_export_and_close_preserves_ledger_and_revokes_access(db):
    acc = _make_member("export@example.com")
    credit_wallet(
        acc,
        amount=25,
        entry_type=LedgerEntryType.PROMO,
        idempotency_key="exp-25",
        bucket=CreditBucket.PROMO,
    )
    ent = grant_entitlement(account=acc, scope_type=TargetType.COURSE, scope_key="calculus")
    ref = get_or_create_referral_code(acc)

    client = _member_client(acc)
    exp_res = client.get("/api/account/export")
    assert exp_res.status_code == 200
    body = exp_res.json()
    assert body["creditWallet"]["available"] == 25
    assert len(body["creditLedger"]) == 1
    assert len(body["entitlements"]) == 1

    close_res = client.post(
        "/api/account/close",
        data=json.dumps({"password": STRONG, "confirm": True}),
        content_type="application/json",
    )
    assert close_res.status_code == 204
    ent.refresh_from_db()
    ref.refresh_from_db()
    assert ent.revoked_at is not None
    assert ref.is_active is False
    assert CreditLedgerEntry.objects.filter(wallet__account=acc).count() == 1


def test_admin_manual_verify_groups_and_learning_detail(db, staff):
    acc = _make_member("pending@example.com", state=AccountState.PENDING, verified=False)
    group = MemberGroup.objects.create(slug="cohort-1", name_fa="گروه اول")

    res_ver = staff.post(
        f"/api/v1/admin/members/{acc.pk}/verify", data="{}", content_type="application/json"
    )
    assert res_ver.status_code == 200
    acc.refresh_from_db()
    assert acc.state == AccountState.ACTIVE
    assert acc.email_verified is True

    res_grp = staff.post(
        f"/api/v1/admin/members/{acc.pk}/groups",
        data=json.dumps({"groupId": group.pk}),
        content_type="application/json",
    )
    assert res_grp.status_code == 201
    res_det = staff.get(f"/api/v1/admin/members/{acc.pk}/learning-detail")
    assert res_det.status_code == 200
    res_del = staff.delete(f"/api/v1/admin/members/{acc.pk}/groups/{group.pk}")
    assert res_del.status_code == 204
    assert AuditLog.objects.filter(action="member.manual_verify").exists()
    assert AuditLog.objects.filter(action="member.group_add").exists()
    assert AuditLog.objects.filter(action="member.group_remove").exists()
