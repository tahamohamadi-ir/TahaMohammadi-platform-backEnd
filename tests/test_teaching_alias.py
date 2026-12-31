"""``/api/teaching/`` is an alias of ``/api/courses/`` and must answer like it."""

from __future__ import annotations

import pytest
from django.test import Client
from django.utils import timezone

from apps.access.models import AccessMode, AccessPolicy, DeniedVisibility, TargetType
from apps.content.models import Course

pytestmark = pytest.mark.django_db


def _course(slug: str) -> Course:
    return Course.objects.create(
        locale="en", slug=slug, title=slug, status="published", published_at=timezone.now()
    )


def test_teaching_list_matches_courses_list():
    for slug in ("algebra", "calculus", "neuro"):
        _course(slug)
    client = Client()
    for query in ("", "?page=2&page_size=2"):
        teaching = client.get(f"/api/teaching/en{query}")
        assert teaching.status_code == 200
        assert teaching.json() == client.get(f"/api/courses/en{query}").json()
    assert client.get("/api/teaching/en").json()["count"] == 3
    assert client.get("/api/teaching/fa").json()["items"] == []


def test_teaching_list_hides_restricted_courses_and_is_not_shared_cached():
    _course("open")
    _course("secret")
    AccessPolicy.objects.create(
        target_type=TargetType.COURSE,
        target_key="secret",
        access_mode=AccessMode.STAFF_ONLY,
        denied_visibility=DeniedVisibility.HIDE,
    )
    res = Client().get("/api/teaching/en")
    assert [c["slug"] for c in res.json()["items"]] == ["open"]
    assert "private" in res["Cache-Control"]
