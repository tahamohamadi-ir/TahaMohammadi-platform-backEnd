"""An ``AdminApiToken`` may only do what its scopes name.

``draft_write`` used to be the fallback for every unrecognised mutation, so a
draft-only token could move credits, anonymize members and bulk-publish.
"""

from __future__ import annotations

import json
import re

import pytest
from django.contrib.auth import get_user_model
from django.test import Client, RequestFactory
from django.utils import timezone

from apps.content.models import Article, Project, ResumeDocument
from apps.membership.models import Account
from apps.security.models import ADMIN_API_TOKEN_SCOPES
from apps.security.tokens import issue_admin_token, required_scope_for_request

ADMIN = "/api/v1/admin"
PASSWORD = "StrongPassword!123"  # pragma: allowlist secret


@pytest.fixture
def staff(db):
    return get_user_model().objects.create_user(
        username="staff@example.com",
        email="staff@example.com",
        password=PASSWORD,
        is_staff=True,
        is_superuser=True,
    )


@pytest.fixture
def member(db):
    user = get_user_model().objects.create_user(
        username="member@example.com", email="member@example.com", password=PASSWORD
    )
    return Account.objects.create(user=user, display_name="Member", locale="en")


@pytest.fixture
def call(staff):
    """``call(scopes, method, path, body)`` as a freshly issued token."""

    def _call(scopes, method, path, body=None, *, content_type="application/json", **extra):
        _, raw = issue_admin_token(user=staff, name="t", scopes=scopes)
        return Client().generic(
            method,
            f"{ADMIN}{path}",
            json.dumps({} if body is None else body),
            content_type=content_type,
            HTTP_AUTHORIZATION=f"Bearer {raw}",
            **extra,
        )

    return _call


DRAFT = ["read", "draft_write"]
CONTENT = ["read", "draft_write", "media_upload", "publish"]


def _live_article(**extra) -> Article:
    return Article.objects.create(
        locale="en",
        slug="live",
        title="Live title",
        body="Body",
        status="published",
        published_at=timezone.now(),
        **extra,
    )


def _if_match(row) -> str:
    return row.updated_at.isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------- members & money


@pytest.mark.parametrize("scopes", [DRAFT, CONTENT])
def test_content_tokens_cannot_touch_members_or_money(call, member, scopes):
    attempts = [
        ("POST", f"/members/{member.pk}/credits/adjust", {"delta": 5000, "reason": "x"}),
        ("POST", f"/members/{member.pk}/points/adjust", {"delta": 5000, "reason": "x"}),
        ("POST", f"/members/{member.pk}/anonymize", {"confirm": True}),
        ("PATCH", f"/members/{member.pk}", {"staffNotes": "x"}),
        ("POST", "/promotions/codes", {"code": "BIG", "kind": "credit_voucher"}),
        ("POST", "/plans", {"slug": "p", "titleFa": "پ", "titleEn": "P"}),
        ("POST", "/access/groups", {"slug": "g"}),
        ("PUT", "/rewards/rules", {}),
    ]
    for method, path, body in attempts:
        res = call(scopes, method, path, body)
        assert res.status_code == 403, f"{method} {path}: {res.status_code}"
        assert "members_admin" in res.json()["message"]
    member.refresh_from_db()
    assert member.display_name == "Member"


def test_members_admin_scope_allows_a_credit_adjustment(call, member):
    res = call(
        ["read", "members_admin"],
        "POST",
        f"/members/{member.pk}/credits/adjust",
        {"delta": 50, "reason": "welcome"},
    )
    assert res.status_code == 200, res.content
    assert res.json()["wallet"]["available"] == 50


# -------------------------------------------------------------------- publishing


@pytest.mark.parametrize("content_type", ["application/json", "text/plain", ""])
def test_draft_token_cannot_create_published_content(call, content_type):
    body = {"locale": "en", "slug": "sneaky", "title": "Sneaky", "status": "published"}
    res = call(DRAFT, "POST", "/content/article", body, content_type=content_type)
    assert res.status_code == 403
    assert not Article.objects.filter(slug="sneaky").exists()


def test_draft_token_cannot_bulk_publish(call):
    row = Article.objects.create(locale="en", slug="d", title="D", status="draft")
    res = call(DRAFT, "POST", "/content/article/bulk-publish", {"ids": [row.pk]})
    assert res.status_code == 403
    row.refresh_from_db()
    assert row.status == "draft"


@pytest.mark.parametrize("status", ["published", "scheduled"])
def test_draft_token_cannot_edit_a_live_or_scheduled_row(call, status):
    row = _live_article()
    Article.objects.filter(pk=row.pk).update(status=status)
    body = {"title": "Changed"}
    extra = {"HTTP_IF_MATCH": _if_match(row)}

    res = call(DRAFT, "PUT", f"/content/article/{row.pk}", body, **extra)
    assert res.status_code == 403
    assert "publish" in res.json()["message"]
    row.refresh_from_db()
    assert row.title == "Live title"

    assert call(CONTENT, "PUT", f"/content/article/{row.pk}", body, **extra).status_code == 200


def test_draft_token_cannot_edit_a_live_project_case_study(call):
    project = Project.objects.create(
        locale="en", slug="p", title="P", status="published", published_at=timezone.now()
    )
    res = call(DRAFT, "PUT", f"/content/project/{project.pk}/case-study", {})
    assert res.status_code == 403


def test_draft_token_cannot_take_a_published_resume_offline(call):
    ResumeDocument.objects.create(
        variant="academic", locale="fa", title="CV", data={}, status="published"
    )
    res = call(DRAFT, "PUT", "/resumes/academic/fa", {"title": "New"})
    assert res.status_code == 403
    assert Client().get("/api/v1/cv/fa/academic").status_code == 200


def test_draft_token_still_creates_and_edits_drafts(call):
    created = call(DRAFT, "POST", "/content/article", {"locale": "en", "slug": "a", "title": "A"})
    assert created.status_code == 201, created.content
    row = Article.objects.get(slug="a")
    res = call(
        DRAFT,
        "PUT",
        f"/content/article/{row.pk}",
        {"title": "B", "fields": {"body": "Text"}},
        HTTP_IF_MATCH=_if_match(row),
    )
    assert res.status_code == 200, res.content


# ---------------------------------------------------------------- account safety


def test_no_token_can_change_the_owner_sign_in(call, staff):
    everything = list(ADMIN_API_TOKEN_SCOPES)
    res = call(
        everything,
        "POST",
        "/auth/change-password",
        {"currentPassword": PASSWORD, "newPassword": f"{PASSWORD}-new"},
    )
    assert res.status_code == 403
    disable = {"otpToken": "000000"}
    assert call(everything, "POST", "/auth/mfa/disable", disable).status_code == 403
    staff.refresh_from_db()
    assert staff.check_password(PASSWORD)


# ------------------------------------------------------------------- classification


def _mutations() -> list[tuple[str, str]]:
    from apps.api.admin_api import admin_api

    schema = admin_api.get_openapi_schema()
    return [
        (method.upper(), path)
        for path, operations in schema["paths"].items()
        for method in operations
        if method in {"post", "put", "patch", "delete"}
    ]


def _scope(method: str, path: str) -> str | None:
    concrete = path.replace("{locale}", "en").replace("{entity}", "article")
    concrete = concrete.replace("{variant}", "academic")
    concrete = re.sub(r"\{[^}]+\}", "1", concrete)
    return required_scope_for_request(RequestFactory().generic(method, concrete))


def test_every_admin_mutation_is_classified():
    """A new route has to be given a scope on purpose; until then tokens get 403."""
    unclassified = [
        f"{method} {path}"
        for method, path in _mutations()
        if "/admin/auth/" not in path and _scope(method, path) not in ADMIN_API_TOKEN_SCOPES
    ]
    assert unclassified == []


def test_sign_in_routes_and_unknown_routes_have_no_scope():
    auth = [(m, p) for m, p in _mutations() if "/admin/auth/" in p]
    assert auth
    assert all(_scope(m, p) is None for m, p in auth)
    assert _scope("POST", f"{ADMIN}/something/new") is None


def test_draft_write_covers_only_these_routes():
    """The whole draft_write surface, pinned: widening it must show up in review."""
    prefix = f"{ADMIN}/"
    actual = {
        f"{m} {p.removeprefix(prefix)}" for m, p in _mutations() if _scope(m, p) == "draft_write"
    }
    assert actual == {
        "POST atlas/versions",
        "POST atlas/versions/{version_id}/clone",
        "PUT atlas/versions/{version_id}/graph",
        "POST atlas/versions/{version_id}/groups",
        "DELETE atlas/versions/{version_id}/groups/{group_key}",
        "PATCH atlas/versions/{version_id}/groups/{group_key}",
        "PUT atlas/versions/{version_id}/groups/{group_key}/members",
        "POST atlas/versions/{version_id}/layout",
        "POST atlas/versions/{version_id}/nodes",
        "DELETE atlas/versions/{version_id}/nodes/{node_key}",
        "PATCH atlas/versions/{version_id}/nodes/{node_key}",
        "POST atlas/versions/{version_id}/preview-token",
        "POST atlas/versions/{version_id}/relations",
        "DELETE atlas/versions/{version_id}/relations/{relation_key}",
        "PATCH atlas/versions/{version_id}/relations/{relation_key}",
        "POST composition",
        "PUT composition/{page_id}",
        "POST content/profile/{id}/sibling-locale",
        "PUT content/project/{id}/case-study",
        "PUT content/project/{id}/diagrams/{diagram_id}",
        "PUT content/project/{id}/screenshots/{screenshot_id}",
        "POST content/{entity}",
        "PUT content/{entity}/{id}",
        "POST content/{entity}/{id}/preview-link",
        "POST content/{entity}/{id}/revisions",
        "POST content/{entity}/{id}/revisions/{revision_id}/restore",
        "POST graph/versions",
        "POST graph/versions/{version_id}/duplicate",
        "PUT graph/versions/{version_id}/payload",
        "POST home-modules/{locale}/validate",
        "POST learning/courses/{course_id}/import/commit",
        "POST learning/courses/{course_id}/import/preview",
        "POST learning/courses/{course_id}/sibling",
        "POST learning/lessons/{lesson_id}/sibling",
        "POST learning/parity",
        "PUT resumes/{variant}/{locale}",
        "PUT site/{locale}",
    }
