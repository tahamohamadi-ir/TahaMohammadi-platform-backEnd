"""Tests for scoped AdminApiToken issuance, auth, scope checks, expiry and revocation."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.test import Client
from django.utils import timezone

from apps.security.models import AdminApiToken, AuditLog
from apps.security.tokens import hash_admin_token, issue_admin_token, resolve_admin_token

pytestmark = pytest.mark.django_db


def _make_staff(email: str = "staff@example.com"):
    return get_user_model().objects.create_user(
        username=email, email=email, password="StrongPassword!123", is_staff=True
    )


def _make_member(email: str = "member@example.com"):
    return get_user_model().objects.create_user(
        username=email, email=email, password="StrongPassword!123", is_staff=False
    )


def test_issue_stores_only_hash_and_prefix():
    user = _make_staff()
    record, raw = issue_admin_token(user=user, name="cli", scopes=["read", "draft_write"])
    assert raw.startswith("tm_adm_")
    assert record.prefix == raw[:12]
    assert record.token_hash == hash_admin_token(raw)
    assert raw not in record.token_hash
    assert resolve_admin_token(raw) == record


def test_non_staff_cannot_receive_token():
    member = _make_member()
    with pytest.raises(ValueError):
        issue_admin_token(user=member, name="bad")


def test_invalid_scope_rejected():
    user = _make_staff()
    with pytest.raises(ValueError):
        issue_admin_token(user=user, name="bad", scopes=["read", "superuser"])


def test_revoked_and_expired_tokens_fail():
    user = _make_staff()
    rec, raw = issue_admin_token(user=user, name="rev", days=5)
    rec.revoked_at = timezone.now()
    rec.save(update_fields=["revoked_at"])
    assert resolve_admin_token(raw) is None

    rec2, raw2 = issue_admin_token(user=user, name="exp", days=1)
    AdminApiToken.objects.filter(pk=rec2.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    assert resolve_admin_token(raw2) is None


def test_bearer_token_read_allowed_publish_blocked_without_scope():
    user = _make_staff()
    _, raw = issue_admin_token(
        user=user, name="agent-draft-only", scopes=["read", "draft_write", "media_upload"]
    )
    client = Client()
    headers = {"HTTP_AUTHORIZATION": f"Bearer {raw}"}

    # Read works with no CSRF cookie
    resp = client.get("/api/v1/admin/auth/me", **headers)
    assert resp.status_code == 200
    assert resp.json()["email"] == user.email

    # Draft create works with no CSRF cookie
    draft_resp = client.post(
        "/api/v1/admin/content/project",
        data=json.dumps(
            {
                "title": "Token Draft",
                "slug": "token-draft",
                "locale": "en",
                "status": "draft",
            }
        ),
        content_type="application/json",
        **headers,
    )
    assert draft_resp.status_code in (200, 201), draft_resp.content
    project_id = draft_resp.json()["id"]
    updated_at = draft_resp.json()["updatedAt"]

    # Transition/publish MUST fail 403 because token lacks 'publish' scope
    pub_resp = client.post(
        f"/api/v1/admin/content/project/{project_id}/transition",
        data=json.dumps({"to": "published"}),
        content_type="application/json",
        HTTP_IF_MATCH=updated_at,
        **headers,
    )
    assert pub_resp.status_code == 403
    assert "publish" in pub_resp.json()["message"]

    # PUT with status='published' MUST also fail 403
    put_pub = client.put(
        f"/api/v1/admin/content/project/{project_id}",
        data=json.dumps({"status": "published"}),
        content_type="application/json",
        HTTP_IF_MATCH=updated_at,
        **headers,
    )
    assert put_pub.status_code == 403


def test_bearer_token_audit_tags_prefix_and_bad_token_returns_401():
    from apps.api.admin_common import _audit_log

    user = _make_staff()
    record, raw = issue_admin_token(user=user, name="audit-test", scopes=["read", "draft_write"])
    client = Client()

    bad = client.get(
        "/api/v1/admin/auth/me",
        HTTP_AUTHORIZATION="Bearer tm_adm_invalid_token_value",
    )
    assert bad.status_code == 401

    resp = client.post(
        "/api/v1/admin/content/project",
        data=json.dumps(
            {
                "title": "Audited",
                "slug": "audited-token-proj",
                "locale": "en",
                "status": "draft",
            }
        ),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {raw}",
    )
    assert resp.status_code in (200, 201)

    class _Req:
        _admin_api_token = record
        META = {"REMOTE_ADDR": "127.0.0.1"}

    req = _Req()
    req.user = user
    _audit_log(req, action="test.token", model_name="project", object_id="1", detail="ok")
    entry = AuditLog.objects.filter(user=user, action="test.token").first()
    assert entry is not None
    assert f"[token:{record.prefix}]" in entry.detail
    assert raw not in entry.detail
