"""Courses repo sync: POST /api/learning/bundle-sync (machine token)."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone

from apps.content.learning_import import _lesson_body
from apps.content.models import Course, Lesson, PublicationSnapshot

FIXTURES = Path(__file__).parent / "fixtures" / "lmd-bundle-v2"
SLUG = "elementary-linear-algebra"
TOKEN = "t" * 40
SOURCE = "tahamohamadi-ir/tahamohamadi-website-courses:courses/elementary-linear-algebra"
URL = "/api/learning/bundle-sync"


@pytest.fixture(autouse=True)
def _token(settings):
    settings.LEARNING_SYNC_TOKEN = TOKEN


@pytest.fixture
def course(db):
    return Course.objects.create(locale="fa", slug=SLUG, title="جبر خطی", status="draft")


@pytest.fixture
def builds(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr("apps.rebuild.github_dispatch.request_site_build_on_commit", calls.append)
    return calls


def _text(name: str = "valid-minimal") -> str:
    return (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")


def _sync(text: str, token: str = TOKEN, **query):
    params = {"course": SLUG, "source": SOURCE, **query}
    qs = "&".join(f"{k}={v}" for k, v in params.items())
    return Client(enforce_csrf_checks=True).post(
        f"{URL}?{qs}",
        text.encode("utf-8"),
        content_type="text/plain; charset=utf-8",
        HTTP_AUTHORIZATION=f"Bearer {token}",
    )


def test_needs_the_token(course, settings):
    assert _sync(_text(), token="wrong" * 8).status_code == 403
    settings.LEARNING_SYNC_TOKEN = ""
    assert _sync(_text(), token="").status_code == 403
    settings.LEARNING_SYNC_TOKEN = "short"
    assert _sync(_text(), token="short").status_code == 403  # too short to trust
    assert Client().get(URL).status_code == 405
    assert not Lesson.objects.exists()


def test_dry_run_writes_nothing(course):
    r = _sync(_text(), dryRun=1)
    assert r.status_code == 200, r.json()
    data = r.json()
    assert data["dryRun"] is True and data["changed"] == ["test-lesson"]
    assert data["newDrafts"] == ["test-lesson"]
    assert not Lesson.objects.exists()
    assert r["Cache-Control"] == "no-store"


def test_first_sync_writes_drafts_and_records_the_repo(course, builds):
    r = _sync(_text())
    assert r.status_code == 200, r.json()
    data = r.json()
    assert data["newDrafts"] == ["test-lesson"] and data["republished"] == []
    assert set(Lesson.objects.values_list("status", flat=True)) == {"draft"}
    assert set(Course.objects.values_list("content_repo", flat=True)) == {SOURCE}
    assert Course.objects.count() == 2  # the English twin was created
    # A new chapter changes the course page, so a build is requested.
    assert data["rebuildRequested"] is True and builds == [f"courses repo sync: {SLUG}"]


def test_published_lessons_take_the_new_text_and_are_republished(course, builds):
    assert _sync(_text()).status_code == 200
    Lesson.objects.update(status="published", published_at=timezone.now())
    builds.clear()
    text = _text().replace("minutes: 5", "minutes: 7", 1)
    r = _sync(text)
    assert r.status_code == 200, r.json()
    data = r.json()
    assert data["republished"] == ["en/test-lesson", "fa/test-lesson"]
    assert set(Lesson.objects.values_list("minutes", flat=True)) == {7}
    assert set(Lesson.objects.values_list("status", flat=True)) == {"published"}
    assert PublicationSnapshot.objects.filter(entity_key="lesson").count() == 2
    assert builds == [f"courses repo sync: {SLUG}"]
    # The same bundle again changes nothing and asks for no build.
    builds.clear()
    again = _sync(text).json()
    assert again["republished"] == [] and again["rebuildRequested"] is False
    assert builds == []


def test_draft_lessons_stay_drafts_when_their_text_changes(course, builds):
    assert _sync(_text()).status_code == 200
    body = _lesson_body(Lesson.objects.get(locale="fa"))
    assert body
    r = _sync(_text().replace("minutes: 5", "minutes: 6", 1))
    assert r.json()["republished"] == []
    assert set(Lesson.objects.values_list("status", flat=True)) == {"draft"}
    assert set(Lesson.objects.values_list("minutes", flat=True)) == {6}


def test_errors_write_nothing(course):
    r = _sync(_text("invalid-FENCE_SEQ"))
    assert r.status_code == 422
    assert r.json()["lessons"][0]["errors"][0]["code"] == "FENCE_SEQ"
    assert not Lesson.objects.exists()


def test_unknown_course_and_missing_slug(db):
    assert _sync(_text()).status_code == 404
    r = Client().post(URL, b"x", content_type="text/plain", HTTP_AUTHORIZATION=f"Bearer {TOKEN}")
    assert r.status_code == 400


def test_too_large_body(course, monkeypatch):
    monkeypatch.setattr("apps.api.learning_repo_sync.MAX_BYTES", 100)
    assert _sync(_text()).status_code == 413


def test_lessons_not_in_the_bundle_are_reported_not_deleted(course):
    assert _sync(_text()).status_code == 200
    Lesson.objects.create(
        locale="fa", course=course, slug="old-lesson", title="قدیمی", status="draft"
    )
    data = _sync(_text()).json()
    assert data["notInBundle"] == ["old-lesson"]
    assert Lesson.objects.filter(slug="old-lesson").exists()


def test_admin_lesson_state_names_the_repo(course, admin_user):
    from django_otp.plugins.otp_totp.models import TOTPDevice

    assert _sync(_text()).status_code == 200
    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    client = Client()
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session["django_otp_device_id"] = device.persistent_id
    session.save()
    row = Lesson.objects.get(locale="en")
    data = client.get(f"/api/v1/admin/learning/lessons/{row.pk}/learning").json()
    assert data["contentRepo"] == SOURCE


def test_manifest_sync_is_atomic_bilingual_and_repeatable(course, builds):
    course.status = "published"
    course.published_at = timezone.now()
    course.save()
    metadata = {
        "slug": SLUG,
        "title": {"fa": "جبر", "en": "Algebra"},
        "description": {"fa": "شرح", "en": "Description"},
        "source": {"title": "GFI and VFI", "authors": "Author", "edition": "8"},
        "level": "intermediate",
    }

    def send(dry=0):
        return Client().post(
            f"{URL}?course={SLUG}&dryRun={dry}",
            {"bundle": _text(), "metadata": metadata},
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {TOKEN}",
        )

    assert send(1).status_code == 200
    assert not Lesson.objects.exists()
    course.refresh_from_db()
    assert not course.source_title
    metadata["slug"] = "wrong"
    assert send().status_code == 422
    metadata["slug"] = SLUG
    assert not Lesson.objects.exists()
    assert send().status_code == 200
    course.refresh_from_db()
    assert course.title == "جبر" and course.status == "published"
    en = Course.objects.get(locale="en", slug=SLUG)
    assert en.status == "draft" and en.title == "Algebra"
    assert en.source_title == course.source_title == "GFI and VFI"
    assert en.source_authors == "Author" and en.source_edition == "8"
    assert not send().json()["rebuildRequested"]
    metadata["description"]["fa"] = "توضیح تازه"
    assert send().json()["rebuildRequested"]
    assert builds
