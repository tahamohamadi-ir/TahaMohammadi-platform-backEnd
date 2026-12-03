"""Learning v2 phase 2: shared widget contract, parity check, language versions."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from django.test import Client
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.composition import lmd
from apps.composition.lmd_bundle import WIDGET_ITEM_TEXT, WIDGET_TRANSLATABLE
from apps.content.learning_import import _lesson_body, _story, _write_story
from apps.content.models import Chapter, Course, Lesson

SITE_CONTRACT = (
    Path(__file__).resolve().parents[2]
    / "Front-End"
    / "public-site"
    / "contracts"
    / "lx-widgets.schema.json"
)
BASE = "/api/v1/admin/learning"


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


def _post(client, url, body=None):
    return client.post(BASE + url, body or {}, content_type="application/json")


# --- contract (P2-01) -------------------------------------------------------


def test_lists_come_from_the_contract():
    c = lmd.CONTRACT
    assert c["version"] == 1
    assert {w["name"] for w in c["widgets"]} == lmd.WIDGETS
    assert {q["name"] for q in c["quizTypes"]} == lmd.QUIZ_TYPES
    assert {"widget", "quiz", "cards"} <= lmd.FENCES
    assert "figure" in lmd.LEAVES and "num" in lmd.TEXT_DIRECTIVES
    assert lmd._NEEDS_CHOICES == {"mcq", "multi"} <= lmd._NEEDS_ANSWER


@pytest.mark.skipif(not SITE_CONTRACT.exists(), reason="public-site checkout not present")
def test_contract_copy_matches_the_site():
    assert json.loads(SITE_CONTRACT.read_text(encoding="utf-8")) == lmd.CONTRACT


def test_bundle_translates_every_field_the_contract_marks():
    known = WIDGET_TRANSLATABLE | set(WIDGET_ITEM_TEXT)
    for w in lmd.CONTRACT["widgets"]:
        assert set(w["translatable"]) <= known, w["name"]


def test_every_ready_snippet_passes_the_backend_validator():
    for w in lmd.CONTRACT["widgets"]:
        if w["status"] == "ready":
            assert lmd.validate_lmd(f"## S\n\n{w['snippet']}\n") == [], w["name"]


# --- parity (B2-02) ---------------------------------------------------------


def test_parity_reports_side_errors_and_mismatches(admin_api_client):
    fa = "## یک\n\nمتن\n\n## دو\n\nمتن\n"
    r = _post(admin_api_client, "/parity", {"fa": fa, "en": "## One\n\ntext\n"})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is False
    assert [i["code"] for i in data["issues"]] == ["STEP_COUNT"]
    r = _post(admin_api_client, "/parity", {"fa": fa, "en": "## A\n\nx\n\n## B\n\n:::nope\n:::\n"})
    codes = {(i["locale"], i["code"]) for i in r.json()["issues"]}
    assert ("en", "STEP_COUNT") not in codes and any(loc == "en" for loc, _ in codes)
    ok = _post(admin_api_client, "/parity", {"fa": fa, "en": "## A\n\nx\n\n## B\n\ny\n"})
    assert ok.json() == {"ok": True, "issues": []}


def test_parity_needs_admin():
    assert Client().post(BASE + "/parity", {}, content_type="application/json").status_code in (
        401,
        403,
    )


# --- language versions (B2-03) ----------------------------------------------


@pytest.fixture
def fa_lesson(db):
    course = Course.objects.create(locale="fa", slug="ela", title="جبر خطی", status="draft")
    chapter = Chapter.objects.create(course=course, slug="ch1", title="فصل ۱", position=1)
    story = _story(course, "one", "fa", "درس یک")
    lesson = Lesson.objects.create(
        course=course,
        chapter=chapter,
        locale="fa",
        slug="one",
        title="درس یک",
        position=3,
        story=story,
        status="draft",
    )
    _write_story(story, "## گام\n\nمتن فارسی\n")
    return lesson


def test_lesson_sibling_creates_course_chapter_and_twin(admin_api_client, fa_lesson):
    info = admin_api_client.get(f"{BASE}/lessons/{fa_lesson.pk}/translation").json()
    assert info["twin"] is None and info["candidates"] == []
    r = _post(admin_api_client, f"/lessons/{fa_lesson.pk}/sibling")
    assert r.status_code == 201, r.json()
    en = Lesson.objects.get(pk=r.json()["id"])
    fa_lesson.refresh_from_db()
    assert en.locale == "en" and en.status == "draft" and en.slug == "one"
    assert en.translation_key == fa_lesson.translation_key is not None
    assert (
        en.course.locale == "en" and en.course.translation_key == fa_lesson.course.translation_key
    )
    assert en.chapter.slug == "ch1" and en.position == 3
    assert _lesson_body(en) == "## گام\n\nمتن فارسی\n"
    info = admin_api_client.get(f"{BASE}/lessons/{fa_lesson.pk}/translation").json()
    assert info["twin"]["id"] == en.pk
    assert _post(admin_api_client, f"/lessons/{fa_lesson.pk}/sibling").status_code == 409


def test_link_existing_lessons_and_courses(admin_api_client, fa_lesson):
    en_course = Course.objects.create(locale="en", slug="la", title="LA", status="draft")
    info = admin_api_client.get(f"{BASE}/courses/{fa_lesson.course_id}/translation").json()
    assert [c["id"] for c in info["candidates"]] == [en_course.pk]
    # Lessons can only link once the courses are linked.
    en = Lesson.objects.create(
        course=en_course, locale="en", slug="first", title="First", status="draft"
    )
    bad = _post(admin_api_client, f"/lessons/{fa_lesson.pk}/link-translation", {"targetId": en.pk})
    assert bad.status_code == 400
    r = _post(
        admin_api_client,
        f"/courses/{fa_lesson.course_id}/link-translation",
        {"targetId": en_course.pk},
    )
    assert r.status_code == 200 and r.json()["twin"]["id"] == en_course.pk
    info = admin_api_client.get(f"{BASE}/lessons/{fa_lesson.pk}/translation").json()
    assert [c["id"] for c in info["candidates"]] == [en.pk]
    r = _post(admin_api_client, f"/lessons/{fa_lesson.pk}/link-translation", {"targetId": en.pk})
    assert r.status_code == 200 and r.json()["twin"]["id"] == en.pk
    again = _post(
        admin_api_client, f"/lessons/{fa_lesson.pk}/link-translation", {"targetId": en.pk}
    )
    assert again.status_code == 409


def test_course_sibling(admin_api_client, fa_lesson):
    r = _post(admin_api_client, f"/courses/{fa_lesson.course_id}/sibling")
    assert r.status_code == 201 and r.json()["locale"] == "en"
    assert _post(admin_api_client, f"/courses/{fa_lesson.course_id}/sibling").status_code == 409


# --- editable learning copy (B2-01) -----------------------------------------

COPY_SEED = Path(lmd.__file__).resolve().parents[1] / "siteconfig" / "seeds" / "learning-copy.json"
SITE_COPY = SITE_CONTRACT.with_name("learning-copy.json")


def test_learning_copy_seed_adds_keys_without_touching_owner_values(db):
    from django.core.management import call_command

    from apps.siteconfig.models import LocalizedSiteSettings

    LocalizedSiteSettings.objects.create(locale="en", managed_copy={"learning.next": "Onward"})
    call_command("seed_managed_copy", file=str(COPY_SEED))
    seed = json.loads(COPY_SEED.read_text(encoding="utf-8"))
    for locale in ("en", "fa"):
        copy = LocalizedSiteSettings.objects.get(locale=locale).managed_copy
        assert set(seed[locale]) <= set(copy)
        assert all(k.startswith("learning.") for k in seed[locale])
    assert LocalizedSiteSettings.objects.get(locale="en").managed_copy["learning.next"] == "Onward"


@pytest.mark.skipif(not SITE_COPY.exists(), reason="public-site checkout not present")
def test_learning_copy_seed_matches_the_site():
    assert json.loads(SITE_COPY.read_text(encoding="utf-8")) == json.loads(
        COPY_SEED.read_text(encoding="utf-8")
    )
