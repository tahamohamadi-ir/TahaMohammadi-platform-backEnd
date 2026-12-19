"""Tests for data-driven ResumeDocument admin/public APIs and on-demand export."""

from __future__ import annotations

import json

import pytest
from django.contrib.auth import get_user_model
from django.test import Client

from apps.content.models import ResumeDocument
from apps.security.tokens import issue_admin_token

pytestmark = pytest.mark.django_db


def _staff():
    return get_user_model().objects.create_user(
        username="cv-admin@example.com",
        email="cv-admin@example.com",
        password="StrongPassword!123",
        is_staff=True,
    )


def _sample_data():
    return {
        "header": {
            "fullName": "طه محمدی",
            "headline": "پژوهشگر هوش مصنوعی",
            "location": "تهران",
            "email": "mohammadi_t@icss.ac.ir",
            "links": [{"label": "GitHub", "url": "https://github.com/tahamohamadi-ir"}],
        },
        "summary": "تست <script>alert(1)</script> امن.",
        "education": [
            {
                "degree": "MSc AI",
                "institution": "ICSS",
                "period": "2026",
                "gpa": "In progress",
            }
        ],
        "experience": [
            {
                "role": "Software Engineer",
                "organization": "MCI",
                "period": "2024 – Present",
                "highlights": ["Built Python/SQL AI workflows."],
            }
        ],
        "projects": [
            {
                "title": "PARS-SQL",
                "period": "2026",
                "summary": "Local Persian Text-to-SQL.",
                "url": "https://github.com/tahamohamadi-ir/ADHD-VTD",
            }
        ],
        "skills": [{"category": "Backend", "items": "Python, Java, SQL"}],
        "languages": [{"name": "Persian", "level": "Native"}],
    }


def test_admin_upsert_if_match_and_scope_enforcement():
    user = _staff()
    _, draft_token = issue_admin_token(
        user=user, name="cv-draft", scopes=["read", "draft_write"]
    )
    _, pub_token = issue_admin_token(
        user=user, name="cv-pub", scopes=["read", "draft_write", "publish"]
    )
    client = Client()

    # Draft creation succeeds without If-Match
    r1 = client.put(
        "/api/v1/admin/resumes/academic/fa",
        data=json.dumps({"title": "رزومه آکادمیک", "data": _sample_data(), "status": "draft"}),
        content_type="application/json",
        HTTP_AUTHORIZATION=f"Bearer {draft_token}",
    )
    assert r1.status_code == 200, r1.content
    rev = r1.json()["updatedAt"]

    # Draft is NOT publicly visible yet
    assert client.get("/api/v1/cv/fa/academic").status_code == 404

    # Updating with stale If-Match returns 409
    r_stale = client.put(
        "/api/v1/admin/resumes/academic/fa",
        data=json.dumps({"title": "New"}),
        content_type="application/json",
        HTTP_IF_MATCH="2020-01-01T00:00:00Z",
        HTTP_AUTHORIZATION=f"Bearer {draft_token}",
    )
    assert r_stale.status_code == 409

    # Draft-only token cannot publish
    r_forbid = client.put(
        "/api/v1/admin/resumes/academic/fa",
        data=json.dumps({"status": "published"}),
        content_type="application/json",
        HTTP_IF_MATCH=rev,
        HTTP_AUTHORIZATION=f"Bearer {draft_token}",
    )
    assert r_forbid.status_code == 403

    # Publish-scoped token succeeds
    r_pub = client.put(
        "/api/v1/admin/resumes/academic/fa",
        data=json.dumps({"status": "published"}),
        content_type="application/json",
        HTTP_IF_MATCH=rev,
        HTTP_AUTHORIZATION=f"Bearer {pub_token}",
    )
    assert r_pub.status_code == 200
    assert r_pub.json()["status"] == "published"


def test_public_read_and_on_demand_exports():
    ResumeDocument.objects.create(
        variant="academic",
        locale="fa",
        title="رزومه آکادمیک",
        data=_sample_data(),
        status="published",
    )
    client = Client()

    listed = client.get("/api/v1/cv/fa")
    assert listed.status_code == 200
    assert len(listed.json()) == 1

    # HTML export escapes unsafe script tags and sets RTL + print script
    html_resp = client.get("/api/v1/cv/fa/academic/export?format=html&print=1")
    assert html_resp.status_code == 200
    body = html_resp.content.decode("utf-8")
    assert 'dir="rtl"' in body
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "window.print()" in body

    # Markdown export downloads with proper Content-Disposition
    md_resp = client.get("/api/v1/cv/fa/academic/export?format=md")
    assert md_resp.status_code == 200
    assert "attachment;" in md_resp["Content-Disposition"]
    assert "# طه محمدی" in md_resp.content.decode("utf-8")

    # JSON export returns structured data
    json_resp = client.get("/api/v1/cv/fa/academic/export?format=json")
    assert json_resp.status_code == 200
    assert json_resp.json()["data"]["header"]["email"] == "mohammadi_t@icss.ac.ir"
