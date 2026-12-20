"""Regression tests for ADR-0014 granular content access, visibility, deny overrides & previews."""

from __future__ import annotations

import json

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from apps.access.content_filter import truncate_markdown_blocks, truncate_story_dict
from apps.access.evaluator import evaluate_access, grant_entitlement
from apps.access.models import (
    AccessMode,
    AccessPolicy,
    DeniedVisibility,
    EntitlementEffect,
    MemberGroup,
    MemberGroupMembership,
    PreviewMode,
    TargetType,
)
from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import (
    Article,
    Book,
    Chapter,
    Course,
    Lesson,
    LifecycleStatus,
    Project,
)
from apps.membership.models import Account, AccountState, Membership, MembershipArea

User = get_user_model()
STRONG = "correct-horse-battery-7"


def _make_member(email: str, name: str = "Member") -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(
        user=user, state=AccountState.ACTIVE, display_name=name, locale="fa"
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
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/account/csrf").json()["csrfToken"]
    return client


@pytest.fixture
def staff_client(db, admin_user) -> Client:
    from django_otp.plugins.otp_totp.models import TOTPDevice

    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session.save()
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    return client


def _make_story(blocks: list[str]) -> CompositionPage:
    story = CompositionPage.objects.create(
        key="test-story-l2",
        kind=CompositionPage.KIND_STORY,
        locale="fa",
        title="Test story",
        status="published",
        published_at=timezone.now(),
    )
    sec = CompositionSection.objects.create(page=story, position=0, layout="1col", enabled=True)
    for idx, text in enumerate(blocks):
        CompositionBlock.objects.create(
            section=sec,
            position=idx,
            block_type="rich_text",
            settings={"text": text},
            enabled=True,
        )
    return story


def test_truncate_markdown_preserves_fenced_blocks():
    md = (
        "Intro paragraph.\n\n```python\nx = 1\n\ny = 2\n```\n\nSecond secret block.\n\nThird block."
    )
    out, truncated = truncate_markdown_blocks(md, 2)
    assert truncated is True
    assert "Intro paragraph." in out
    assert "x = 1\n\ny = 2" in out
    assert "Second secret block." not in out
    assert "Third block." not in out


def test_truncate_story_dict_limits_blocks():
    story = {
        "title": "Demo",
        "sections": [
            {"id": "s1", "blocks": [{"t": 1}, {"t": 2}, {"t": 3}]},
            {"id": "s2", "blocks": [{"t": 4}]},
        ],
    }
    out, truncated = truncate_story_dict(story, 2)
    assert truncated is True
    assert len(out["sections"]) == 1
    assert out["sections"][0]["blocks"] == [{"t": 1}, {"t": 2}]


def test_project_and_book_section_inheritance(db):
    AccessPolicy.objects.create(
        target_type=TargetType.SECTION,
        target_key="projects",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.HIDE,
    )
    AccessPolicy.objects.create(
        target_type=TargetType.SECTION,
        target_key="books",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.SHOW_LOCKED,
    )
    dec_proj = evaluate_access(None, TargetType.PROJECT, "secret-proj")
    assert dec_proj.allowed is False
    assert dec_proj.inherited_from == "section"
    assert dec_proj.denied_visibility == DeniedVisibility.HIDE

    dec_book = evaluate_access(None, TargetType.BOOK, "my-book")
    assert dec_book.allowed is False
    assert dec_book.inherited_from == "section"
    assert dec_book.denied_visibility == DeniedVisibility.SHOW_LOCKED


def test_explicit_user_deny_overrides_group_course_allow(db):
    course = Course.objects.create(
        locale="fa",
        slug="lin-alg",
        title="جبر خطی",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    chap = Chapter.objects.create(course=course, slug="ch1", title="فصل ۱", position=0)
    lesson_ok = Lesson.objects.create(
        course=course,
        chapter=chap,
        locale="fa",
        slug="l1",
        title="درس ۱",
        summary="خلاصه ۱",
        position=1,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    lesson_blocked = Lesson.objects.create(
        course=course,
        chapter=chap,
        locale="fa",
        slug="l2",
        title="درس ۲",
        summary="خلاصه ۲",
        position=2,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
        story=_make_story(["بخش اول", "بخش دوم", "بخش مخفی"]),
    )

    AccessPolicy.objects.create(
        target_type=TargetType.COURSE,
        target_key="lin-alg",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.SHOW_LOCKED,
        preview_mode=PreviewMode.FIRST_N_BLOCKS,
        preview_blocks=1,
    )

    group = MemberGroup.objects.create(slug="cohort-1", name_fa="گروه ۱")
    alice = _make_member("alice@example.com", "Alice")
    MemberGroupMembership.objects.create(group=group, account=alice)
    grant_entitlement(
        group=group,
        scope_type=TargetType.COURSE,
        scope_key="lin-alg",
        effect=EntitlementEffect.ALLOW,
    )
    grant_entitlement(
        account=alice,
        scope_type=TargetType.LESSON,
        scope_key="lin-alg/l2",
        effect=EntitlementEffect.DENY,
        reason="Not ready",
    )

    alice_client = _member_client(alice)
    r_ok = alice_client.get(f"/api/v1/lessons/fa/lin-alg/{lesson_ok.slug}")
    assert r_ok.status_code == 200
    assert r_ok.json()["access"]["locked"] is False
    assert r_ok["Cache-Control"] == "private, no-store"

    r_blocked = alice_client.get(f"/api/v1/lessons/fa/lin-alg/{lesson_blocked.slug}")
    assert r_blocked.status_code == 200
    body = r_blocked.json()
    assert body["access"]["locked"] is True
    assert body["access"]["reason"] == "explicit_deny"
    assert body["access"]["previewMode"] == "first_n_blocks"
    assert body["access"]["previewTruncated"] is True
    assert len(body["story"]["sections"][0]["blocks"]) == 1
    assert "بخش مخفی" not in json.dumps(body, ensure_ascii=False)


def test_hide_and_show_locked_on_projects_books_articles(db, staff_client):
    Project.objects.create(
        locale="en",
        slug="pub-proj",
        title="Public Project",
        objective="Open objective",
        methods_summary="Open methods",
        show_on_projects=True,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Project.objects.create(
        locale="en",
        slug="hidden-proj",
        title="Hidden Project",
        objective="Secret objective",
        methods_summary="Secret methods",
        code_url="https://example.com/private-code",
        show_on_projects=True,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Project.objects.create(
        locale="en",
        slug="locked-proj",
        title="Locked Project",
        objective="Teaser objective",
        methods_summary="Locked methods",
        code_url="https://example.com/locked-code",
        show_on_projects=True,
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Book.objects.create(
        locale="en",
        slug="locked-book",
        title="Locked Book",
        description="Teaser desc",
        url="https://example.com/private-pdf",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Article.objects.create(
        locale="en",
        slug="preview-art",
        title="Preview Article",
        excerpt="Short teaser",
        body="Block one.\n\nBlock two.\n\nSecret block three.",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )

    AccessPolicy.objects.create(
        target_type=TargetType.PROJECT,
        target_key="hidden-proj",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.HIDE,
    )
    AccessPolicy.objects.create(
        target_type=TargetType.PROJECT,
        target_key="locked-proj",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.SHOW_LOCKED,
    )
    AccessPolicy.objects.create(
        target_type=TargetType.BOOK,
        target_key="locked-book",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.SHOW_LOCKED,
    )
    AccessPolicy.objects.create(
        target_type=TargetType.ARTICLE,
        target_key="preview-art",
        access_mode=AccessMode.ENTITLED,
        denied_visibility=DeniedVisibility.SHOW_LOCKED,
        preview_mode=PreviewMode.FIRST_N_BLOCKS,
        preview_blocks=2,
    )

    anon = Client()
    list_res = anon.get("/api/projects/en")
    assert list_res.status_code == 200
    slugs = [p["slug"] for p in list_res.json()["items"]]
    assert "pub-proj" in slugs
    assert "locked-proj" in slugs
    assert "hidden-proj" not in slugs

    assert anon.get("/api/projects/en/hidden-proj").status_code == 404

    locked_res = anon.get("/api/projects/en/locked-proj")
    assert locked_res.status_code == 200
    locked_data = locked_res.json()
    assert locked_data["access"]["locked"] is True
    assert locked_data["objective"] == "Teaser objective"
    assert locked_data["methods_summary"] == ""
    assert locked_data["code_url"] == ""

    book_res = anon.get("/api/books/en/locked-book")
    assert book_res.status_code == 200
    assert book_res.json()["access"]["locked"] is True
    assert book_res.json()["url"] == ""

    art_res = anon.get("/api/articles/en/preview-art")
    assert art_res.status_code == 200
    art_data = art_res.json()
    assert art_data["access"]["locked"] is True
    assert art_data["access"]["previewTruncated"] is True
    assert "Block one." in art_data["body"]
    assert "Block two." in art_data["body"]
    assert "Secret block three." not in art_data["body"]

    # Staff sees everything unlocked.
    assert staff_client.get("/api/projects/en/hidden-proj").status_code == 200

    # Member granted hidden-proj + locked-proj discovers them via private-catalog.
    bob = _make_member("bob@example.com", "Bob")
    grant_entitlement(account=bob, scope_type=TargetType.PROJECT, scope_key="hidden-proj")
    grant_entitlement(account=bob, scope_type=TargetType.PROJECT, scope_key="locked-proj")
    bob_client = _member_client(bob)

    assert bob_client.get("/api/projects/en/hidden-proj").status_code == 200
    cat_res = bob_client.get("/api/account/private-catalog?locale=en&types=project")
    assert cat_res.status_code == 200
    cat = cat_res.json()
    assert [i["slug"] for i in cat["unlockedHidden"]] == ["hidden-proj"]
    assert cat["unlockedLocked"] == [{"targetType": "project", "targetKey": "locked-proj"}]


def test_admin_catalog_inspect_bulk_and_group_detail(db, staff_client):
    Project.objects.create(
        locale="fa",
        slug="p1",
        title="پروژه ۱",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    Book.objects.create(
        locale="fa",
        slug="b1",
        title="کتاب ۱",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    bob = _make_member("carol@example.com", "Carol")
    grp = MemberGroup.objects.create(slug="vip", name_fa="اعضای ویژه")
    MemberGroupMembership.objects.create(group=grp, account=bob)

    bulk_pol = staff_client.post(
        "/api/v1/admin/access/bulk-policy",
        data=json.dumps(
            {
                "targets": [
                    {"targetType": "project", "targetKey": "p1"},
                    {"targetType": "book", "targetKey": "b1"},
                ],
                "accessMode": "entitled",
                "deniedVisibility": "hide",
                "previewMode": "summary",
                "previewBlocks": 3,
                "note": "Batch lock",
            }
        ),
        content_type="application/json",
    )
    assert bulk_pol.status_code == 200
    assert bulk_pol.json()["count"] == 2

    bulk_grant = staff_client.post(
        "/api/v1/admin/access/bulk-entitlements",
        data=json.dumps(
            {
                "action": "grant",
                "effect": "allow",
                "accountIds": [bob.pk],
                "groupIds": [grp.pk],
                "targets": [{"targetType": "project", "targetKey": "p1"}],
                "reason": "VIP release",
            }
        ),
        content_type="application/json",
    )
    assert bulk_grant.status_code == 200
    assert bulk_grant.json()["created"] == 2

    # Idempotent re-grant skips duplicates
    bulk_grant_again = staff_client.post(
        "/api/v1/admin/access/bulk-entitlements",
        data=json.dumps(
            {
                "action": "grant",
                "effect": "allow",
                "accountIds": [bob.pk],
                "targets": [{"targetType": "project", "targetKey": "p1"}],
            }
        ),
        content_type="application/json",
    )
    assert bulk_grant_again.status_code == 200
    assert bulk_grant_again.json()["skipped"] == 1

    catalog = staff_client.get("/api/v1/admin/access/catalog?type=project")
    assert catalog.status_code == 200
    p1_row = next(i for i in catalog.json()["items"] if i["targetKey"] == "p1")
    assert p1_row["effectiveAccessMode"] == "entitled"
    assert p1_row["effectiveDeniedVisibility"] == "hide"
    assert p1_row["allowCount"] == 2

    inspect = staff_client.get("/api/v1/admin/access/items/project/p1")
    assert inspect.status_code == 200
    assert len(inspect.json()["entitlements"]) == 2

    grp_detail = staff_client.get(f"/api/v1/admin/access/groups/{grp.pk}/detail")
    assert grp_detail.status_code == 200
    assert len(grp_detail.json()["members"]) == 1
    assert len(grp_detail.json()["entitlements"]) == 1

    bulk_revoke = staff_client.post(
        "/api/v1/admin/access/bulk-entitlements",
        data=json.dumps(
            {
                "action": "revoke",
                "accountIds": [bob.pk],
                "targets": [{"targetType": "project", "targetKey": "p1"}],
            }
        ),
        content_type="application/json",
    )
    assert bulk_revoke.status_code == 200
    assert bulk_revoke.json()["revoked"] == 1
