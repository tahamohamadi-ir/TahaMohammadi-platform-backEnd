"""Tests for Wave 2A/4A: bulk lesson export, protected media downloads, and MCP access tools."""

from __future__ import annotations

import json

import pytest
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.utils import timezone

from apps.access.evaluator import grant_entitlement
from apps.access.models import (
    AccessMode,
    AccessPolicy,
    DeniedVisibility,
    EntitlementEffect,
    PreviewMode,
    TargetType,
)
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import Book, Chapter, Course, Lesson, LifecycleStatus
from apps.media.models import Media
from apps.membership.models import Account, AccountState, Membership, MembershipArea
from tools.taha_cms_mcp import server as mcp_server

User = get_user_model()
STRONG = "correct-horse-battery-7"


def _make_member(email: str) -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(
        user=user, state=AccountState.ACTIVE, display_name="Reader", locale="fa"
    )
    account.mark_verified()
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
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
    return client


def _story(key: str, texts: list[str]) -> CompositionPage:
    page = CompositionPage.objects.create(
        key=key,
        kind=CompositionPage.KIND_STORY,
        locale="fa",
        title=key,
        status="published",
        published_at=timezone.now(),
    )
    sec = CompositionSection.objects.create(page=page, position=0, layout="1col", enabled=True)
    for idx, t in enumerate(texts):
        CompositionBlock.objects.create(
            section=sec, position=idx, block_type="rich_text", settings={"text": t}, enabled=True
        )
    return page


def test_bulk_lessons_respects_hide_locked_and_deny(db):
    course = Course.objects.create(
        locale="fa",
        slug="bulk-la",
        title="جبر",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    ch = Chapter.objects.create(course=course, slug="ch1", title="فصل ۱", position=0)
    Lesson.objects.create(
        course=course,
        chapter=ch,
        locale="fa",
        slug="pub",
        title="عمومی",
        position=1,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
        story=_story("bulk-pub", ["بخش آزاد"]),
    )
    Lesson.objects.create(
        course=course,
        chapter=ch,
        locale="fa",
        slug="locked",
        title="قفل‌شده",
        position=2,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
        story=_story("bulk-locked", ["پیش‌نمایش", "راز"]),
    )
    Lesson.objects.create(
        course=course,
        chapter=ch,
        locale="fa",
        slug="hidden",
        title="مخفی",
        position=3,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
        story=_story("bulk-hidden", ["کاملاً مخفی"]),
    )

    AccessPolicy.objects.create(
        target_type=TargetType.LESSON,
        target_key="bulk-la/locked",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.SHOW_LOCKED,
        preview_mode=PreviewMode.FIRST_N_BLOCKS,
        preview_blocks=1,
    )
    AccessPolicy.objects.create(
        target_type=TargetType.LESSON,
        target_key="bulk-la/hidden",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.HIDE,
    )

    anon = Client()
    res = anon.get("/api/v1/lessons/fa/bulk?course=bulk-la")
    assert res.status_code == 200
    assert res["Cache-Control"] == "private, no-store"
    data = res.json()
    slugs = [i["slug"] for i in data["items"]]
    assert slugs == ["pub", "locked"]
    locked_item = data["items"][1]
    assert locked_item["access"]["locked"] is True
    assert locked_item["access"]["previewTruncated"] is True
    assert "راز" not in json.dumps(locked_item, ensure_ascii=False)

    alice = _make_member("alice_bulk@example.com")
    grant_entitlement(
        account=alice,
        scope_type=TargetType.COURSE,
        scope_key="bulk-la",
        effect=EntitlementEffect.ALLOW,
    )
    grant_entitlement(
        account=alice,
        scope_type=TargetType.LESSON,
        scope_key="bulk-la/pub",
        effect=EntitlementEffect.DENY,
    )
    alice_client = _member_client(alice)
    ares = alice_client.get("/api/v1/lessons/fa/bulk?course=bulk-la")
    assert ares.status_code == 200
    by_slug = {i["slug"]: i for i in ares.json()["items"]}
    assert set(by_slug) == {"pub", "locked", "hidden"}
    assert by_slug["pub"]["access"]["reason"] == "explicit_deny"
    assert by_slug["hidden"]["access"]["locked"] is False


@pytest.mark.django_db
def test_protected_media_download_and_x_accel_redirect(settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path)
    pdf = SimpleUploadedFile(
        "guide.pdf", b"%PDF-1.4\n%test\n%%EOF\n", content_type="application/pdf"
    )
    media = Media.objects.create(file=pdf, title="Secret PDF", is_active=True)
    Book.objects.create(
        locale="en",
        slug="priv-book",
        title="Private Book",
        cover_media=media,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    AccessPolicy.objects.create(
        target_type=TargetType.BOOK,
        target_key="priv-book",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.HIDE,
    )

    anon = Client()
    assert anon.get(f"/api/media/{media.pk}/download").status_code == 404

    AccessPolicy.objects.filter(target_key="priv-book").update(
        denied_visibility=DeniedVisibility.SHOW_LOCKED
    )
    assert anon.get(f"/api/media/{media.pk}/download").status_code == 403

    member = _make_member("reader@example.com")
    grant_entitlement(account=member, scope_type=TargetType.BOOK, scope_key="priv-book")
    mc = _member_client(member)
    ok_stream = mc.get(f"/api/media/{media.pk}/download")
    assert ok_stream.status_code == 200
    assert ok_stream["Cache-Control"] == "private, no-store"
    assert ok_stream["X-Content-Type-Options"] == "nosniff"

    settings.PROTECTED_MEDIA_ACCEL_PREFIX = "/_protected_media"
    ok_accel = mc.get(f"/api/media/{media.pk}/download")
    assert ok_accel.status_code == 200
    assert ok_accel["X-Accel-Redirect"].startswith("/_protected_media/")


def test_mcp_server_exposes_access_tools():
    names = {t["name"] for t in mcp_server.TOOLS}
    expected = {
        "cms_access_catalog",
        "cms_access_inspect",
        "cms_access_set_policy",
        "cms_access_bulk_policy",
        "cms_access_bulk_entitlements",
    }
    assert expected.issubset(names)

    class _StubClient:
        def access_catalog(self, *, type_filter=None, q=None):
            return {"type": type_filter, "q": q}

        def access_set_policy(self, t_type, t_key, **kw):
            return {"targetType": t_type, "targetKey": t_key, **kw}

    cat = mcp_server.handle_message(
        _StubClient(),
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "cms_access_catalog", "arguments": {"type": "project"}},
        },
    )
    assert cat["result"]["isError"] is False
    assert json.loads(cat["result"]["content"][0]["text"])["type"] == "project"

    pol = mcp_server.handle_message(
        _StubClient(),
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "cms_access_set_policy",
                "arguments": {
                    "targetType": "book",
                    "targetKey": "b1",
                    "accessMode": "entitled",
                    "deniedVisibility": "hide",
                },
            },
        },
    )
    assert pol["result"]["isError"] is False
    parsed = json.loads(pol["result"]["content"][0]["text"])
    assert parsed["denied_visibility"] == "hide"
