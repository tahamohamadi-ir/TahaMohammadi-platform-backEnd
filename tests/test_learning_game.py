"""Learning game settings and badges (Learning v2 B4-01)."""

from __future__ import annotations

import pytest
from django.test import Client
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.content import game_defaults as d
from apps.content.models import LearningBadge, LearningGameSettings


@pytest.fixture
def admin_api_client(db, admin_user):
    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    client = Client(enforce_csrf_checks=True)
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session["django_otp_device_id"] = device.persistent_id
    session.save()
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    return client


def test_seed_migration_creates_defaults(db):
    assert LearningGameSettings.objects.filter(locale="fa").exists()
    assert LearningBadge.objects.filter(locale="en").count() == len(d.BADGES)
    for row in d.badge_rows("fa"):
        assert d.check_rule(row["rule"]) is None
        assert row["icon"] in d.BADGE_ICONS


def test_public_game_endpoint(db, client):
    r = client.get("/api/learning/game/fa")
    assert r.status_code == 200
    body = r.json()
    assert body["rules"]["lesson"] == d.XP_RULES["lesson"]
    assert body["levels"][0] == "اسکالر"
    assert body["level_step"] == 100
    assert {b["slug"] for b in body["badges"]} >= {"first-lesson", "exam-ace"}
    LearningBadge.objects.filter(locale="fa", slug="exam-ace").update(enabled=False)
    slugs = {b["slug"] for b in client.get("/api/learning/game/fa").json()["badges"]}
    assert "exam-ace" not in slugs
    assert client.get("/api/learning/game/de").status_code == 404


def test_public_game_falls_back_to_defaults(db, client):
    LearningGameSettings.objects.all().delete()
    body = client.get("/api/learning/game/en").json()
    assert body["levels"] == d.LEVEL_NAMES["en"]
    assert body["celebrations"]["badge"] == d.CELEBRATIONS["en"]["badge"]


@pytest.mark.parametrize(
    "rule,ok",
    [
        ({"type": "lessons_done", "n": 3}, True),
        ({"type": "exam_score", "min": 80}, True),
        ({"type": "exam_score", "min": 80, "chapter": "ch3"}, True),
        ({"type": "lessons_done"}, False),
        ({"type": "lessons_done", "n": 0}, False),
        ({"type": "lessons_done", "n": True}, False),
        ({"type": "chapter_mastered", "chapter": ""}, False),
        ({"type": "nope", "n": 1}, False),
        ({"type": "quiz_streak", "n": 2, "extra": 1}, False),
        ("lessons_done", False),
    ],
)
def test_check_rule(rule, ok):
    assert (d.check_rule(rule) is None) is ok


def test_admin_game_settings(admin_api_client):
    base = "/api/v1/admin/learning/game/en"
    got = admin_api_client.get(base).json()
    assert got["xpRules"]["quiz_first"] == 10
    r = admin_api_client.put(
        base,
        {"xpRules": {"lesson": 50}, "levelNames": ["A", " ", "B"], "celebrations": {"goal": "Yes"}},
        content_type="application/json",
    )
    assert r.status_code == 200
    assert r.json()["xpRules"]["lesson"] == 50 and r.json()["xpRules"]["step"] == 2
    assert r.json()["levelNames"] == ["A", "B"]
    assert r.json()["celebrations"]["goal"] == "Yes"
    for bad in ({"xpRules": {"nope": 1}}, {"levelStep": 1}, {"celebrations": {"x": "y"}}):
        assert admin_api_client.put(base, bad, content_type="application/json").status_code == 400
    assert admin_api_client.get("/api/v1/admin/learning/game/xx").status_code == 404


def test_admin_badge_crud(admin_api_client):
    base = "/api/v1/admin/learning/game/fa/badges"
    assert len(admin_api_client.get(base).json()) == len(d.BADGES)
    new = {
        "slug": "night-owl",
        "title": "جغد",
        "icon": "star",
        "rule": {"type": "streak_days", "n": 2},
    }
    r = admin_api_client.post(base, new, content_type="application/json")
    assert r.status_code == 201 and r.json()["position"] == len(d.BADGES)
    assert admin_api_client.post(base, new, content_type="application/json").status_code == 409
    bad_rule = {**new, "slug": "x", "rule": {"type": "streak_days"}}
    assert admin_api_client.post(base, bad_rule, content_type="application/json").status_code == 400
    bad_icon = {**new, "slug": "y", "icon": "rocket"}
    assert admin_api_client.post(base, bad_icon, content_type="application/json").status_code == 400
    bid = r.json()["id"]
    p = admin_api_client.patch(
        f"/api/v1/admin/learning/badges/{bid}",
        {"enabled": False, "rule": {"type": "exam_score", "min": 90}},
        content_type="application/json",
    )
    assert p.status_code == 200 and p.json()["enabled"] is False
    assert admin_api_client.delete(f"/api/v1/admin/learning/badges/{bid}").status_code == 204
    assert admin_api_client.delete(f"/api/v1/admin/learning/badges/{bid}").status_code == 404


def test_admin_game_requires_admin(db, client):
    assert client.get("/api/v1/admin/learning/game/fa").status_code in (401, 403)
