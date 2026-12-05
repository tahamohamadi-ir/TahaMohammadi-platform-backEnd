"""Learning v2 B1-04: import an LMD bundle v2 through the admin API."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone
from django_otp.plugins.otp_totp.models import TOTPDevice

from apps.content.learning_import import _lesson_body
from apps.content.models import Chapter, Course, Lesson

FIXTURES = Path(__file__).parent / "fixtures" / "lmd-bundle-v2"
SLUG = "elementary-linear-algebra"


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


@pytest.fixture
def course(db):
    return Course.objects.create(locale="fa", slug=SLUG, title="جبر خطی", status="draft")


def _text(name: str) -> str:
    return (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")


def _post(client, course, step, text, **extra):
    return client.post(
        f"/api/v1/admin/learning/courses/{course.pk}/import/{step}",
        {"text": text, **extra},
        content_type="application/json",
    )


def test_preview_writes_nothing_and_reports_create(admin_api_client, course):
    r = _post(admin_api_client, course, "preview", _text("valid-minimal"))
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["chapters"][0]["action"] == "create"
    assert data["lessons"][0]["action"] == "create"
    assert not Lesson.objects.exists() and not Chapter.objects.exists()


def test_commit_creates_both_locales_with_merged_english(admin_api_client, course):
    r = _post(admin_api_client, course, "commit", _text("valid-minimal"), acceptWarnings=True)
    assert r.status_code == 200, r.json()
    en_course = Course.objects.get(locale="en", slug=SLUG)
    assert en_course.translation_key == Course.objects.get(pk=course.pk).translation_key
    fa = Lesson.objects.get(locale="fa", slug="test-lesson")
    en = Lesson.objects.get(locale="en", slug="test-lesson")
    assert fa.status == en.status == "draft"
    assert fa.translation_key == en.translation_key
    assert fa.chapter.slug == en.chapter.slug == "ch9" and fa.position == 0
    assert "answer:" in _lesson_body(en)  # neutral field copied from Persian
    again = _post(admin_api_client, course, "preview", _text("valid-minimal")).json()
    assert again["lessons"][0]["action"] == "unchanged"
    assert again["chapters"][0]["action"] == "unchanged"


def test_commit_refuses_errors_with_422(admin_api_client, course):
    r = _post(admin_api_client, course, "commit", _text("invalid-FENCE_SEQ"), acceptWarnings=True)
    assert r.status_code == 422
    assert r.json()["lessons"][0]["errors"][0]["code"] == "FENCE_SEQ"
    assert not Lesson.objects.exists()


def test_commit_needs_accept_warnings(admin_api_client, course):
    r = _post(admin_api_client, course, "commit", _text("valid-minimal"))
    assert r.status_code == 409
    assert r.json()["lessons"][0]["warnings"]
    assert not Lesson.objects.exists()


def test_published_lesson_is_blocked(admin_api_client, course):
    _post(admin_api_client, course, "commit", _text("valid-minimal"), acceptWarnings=True)
    Lesson.objects.filter(locale="fa").update(status="published", published_at=timezone.now())
    changed = _text("valid-minimal").replace("minutes: ", "minutes: 1", 1)
    r = _post(admin_api_client, course, "commit", changed, acceptWarnings=True)
    assert r.status_code == 422
    assert r.json()["lessons"][0]["action"] == "blocked"


def test_bundle_for_another_course_is_refused(admin_api_client, course):
    text = _text("valid-minimal").replace(f"course: {SLUG}", "course: other", 1)
    r = _post(admin_api_client, course, "preview", text)
    assert r.json()["ok"] is False
    assert r.json()["errors"][0]["code"] == "COURSE_MISMATCH"


def test_full_chapter_imports(admin_api_client, course):
    r = _post(admin_api_client, course, "commit", _text("valid-full"), acceptWarnings=True)
    assert r.status_code == 200, r.json()
    slugs = list(
        Lesson.objects.filter(locale="en", chapter__slug="ch3")
        .order_by("position")
        .values_list("slug", flat=True)
    )
    assert slugs[0] == "det-2x2" and len(slugs) == 5


def test_import_requires_admin(course):
    r = Client().post(
        f"/api/v1/admin/learning/courses/{course.pk}/import/preview",
        {"text": ""},
        content_type="application/json",
    )
    assert r.status_code in (401, 403)


# ------------------------------------------------ B1-05 / B1-06


def _imported(client, course):
    r = _post(client, course, "commit", _text("valid-full"), acceptWarnings=True)
    assert r.status_code == 200, r.json()
    return Lesson.objects.get(locale="fa", slug="cofactor-expansion")


def test_import_sets_concepts_and_requires(admin_api_client, course):
    fa = _imported(admin_api_client, course)
    assert list(fa.requires.values_list("slug", flat=True)) == ["det-2x2"]
    assert fa.requires.get().locale == "fa"
    again = _post(admin_api_client, course, "preview", _text("valid-full")).json()
    assert {lesson["action"] for lesson in again["lessons"]} == {"unchanged"}


def test_review_checks_patch(admin_api_client, course):
    fa = _imported(admin_api_client, course)
    url = f"/api/v1/admin/learning/lessons/{fa.pk}/review-checks"
    r = admin_api_client.patch(url, {"answers": True}, content_type="application/json")
    assert r.status_code == 200
    assert r.json()["reviewChecks"] == {"solutions": False, "answers": True, "translation": False}


def test_publish_pair_publishes_both_with_snapshots(admin_api_client, course):
    from apps.content.models import PublicationSnapshot

    fa = _imported(admin_api_client, course)
    r = admin_api_client.post(
        f"/api/v1/admin/learning/lessons/{fa.pk}/publish-pair", {}, content_type="application/json"
    )
    assert r.status_code == 200, r.json()
    assert {m["status"] for m in r.json()["lessons"]} == {"published"}
    rows = Lesson.objects.filter(slug="cofactor-expansion")
    assert all(row.published_at for row in rows) and rows.count() == 2
    snaps = PublicationSnapshot.objects.filter(entity_key="lesson", slug="cofactor-expansion")
    assert snaps.count() == 2


def test_publish_pair_without_twin_needs_confirm(admin_api_client, course):
    fa = _imported(admin_api_client, course)
    Lesson.objects.filter(locale="en", slug=fa.slug).delete()
    url = f"/api/v1/admin/learning/lessons/{fa.pk}/publish-pair"
    r = admin_api_client.post(url, {}, content_type="application/json")
    assert r.status_code == 409 and "PAIR_INCOMPLETE" in r.content.decode()
    r = admin_api_client.post(url, {"confirmSingle": True}, content_type="application/json")
    assert r.status_code == 200 and len(r.json()["lessons"]) == 1


def test_public_lesson_exposes_concepts_and_requires(admin_api_client, course):
    fa = _imported(admin_api_client, course)
    Course.objects.filter(pk=course.pk).update(status="published", published_at=timezone.now())
    for slug in ("det-2x2", "cofactor-expansion"):
        row = Lesson.objects.get(locale="fa", slug=slug)
        admin_api_client.post(
            f"/api/v1/admin/learning/lessons/{row.pk}/publish-pair",
            {},
            content_type="application/json",
        )
    data = Client().get(f"/api/v1/lessons/fa/{SLUG}/{fa.slug}").json()
    assert data["requires"] == ["det-2x2"]
    assert data["concepts"] == fa.concepts and data["concepts"]


def test_export_import_export_round_trip(admin_api_client, course):
    from apps.content.management.commands.export_learning_bundle import export_bundle
    from apps.content.models import Chapter as Ch

    _imported(admin_api_client, course)
    first = export_bundle(Course.objects.get(pk=course.pk), ["ch3"])
    Lesson.objects.all().delete()
    Ch.objects.all().delete()
    r = _post(admin_api_client, course, "commit", first, acceptWarnings=True)
    assert r.status_code == 200, r.json()
    assert export_bundle(Course.objects.get(pk=course.pk), ["ch3"]) == first


def test_lesson_learning_state_and_update(admin_api_client, course):
    fa = _imported(admin_api_client, course)
    url = f"/api/v1/admin/learning/lessons/{fa.pk}/learning"
    data = admin_api_client.get(url).json()
    assert data["twin"]["locale"] == "en" and data["requires"] == ["det-2x2"]
    assert "cofactor-expansion" not in [x["slug"] for x in data["courseLessons"]]
    r = admin_api_client.put(
        url, {"concepts": ["minor"], "requires": []}, content_type="application/json"
    )
    assert r.status_code == 200 and r.json()["requires"] == [] and r.json()["concepts"] == ["minor"]
    bad = admin_api_client.put(url, {"requires": ["nope"]}, content_type="application/json")
    assert bad.status_code == 400


def test_import_command_writes_drafts(course, capsys):
    from django.core.management import CommandError, call_command

    path = str(FIXTURES / "valid-minimal.txt")
    with pytest.raises(CommandError):
        call_command("lmd_bundle_import", path, "--course", SLUG)  # warnings
    call_command("lmd_bundle_import", path, "--course", SLUG, "--dry-run", "--accept-warnings")
    assert not Lesson.objects.exists()
    call_command("lmd_bundle_import", path, "--course", SLUG, "--accept-warnings")
    assert set(Lesson.objects.values_list("status", flat=True)) == {"draft"}
    assert Lesson.objects.count() == 2


def test_operator_import_updates_and_publishes(course):
    from django.core.management import CommandError, call_command

    path = str(FIXTURES / "valid-minimal.txt")
    call_command("lmd_bundle_import", path, "--course", SLUG, "--accept-warnings", "--publish")
    assert set(Lesson.objects.values_list("status", flat=True)) == {"published"}
    text = _text("valid-minimal").replace("minutes: 5", "minutes: 7", 1)
    tmp = FIXTURES.parent / "tmp-operator.txt"
    tmp.write_text(text, encoding="utf-8")
    try:
        with pytest.raises(CommandError):  # published lessons are blocked by default
            call_command("lmd_bundle_import", str(tmp), "--course", SLUG, "--accept-warnings")
        call_command(
            "lmd_bundle_import",
            str(tmp),
            "--course",
            SLUG,
            "--accept-warnings",
            "--update-published",
            "--publish",
        )
    finally:
        tmp.unlink()
    assert set(Lesson.objects.values_list("minutes", flat=True)) == {7}
    from apps.content.models import PublicationSnapshot

    assert PublicationSnapshot.objects.filter(entity_key="lesson").count() == 4


GLOSSARY = """@@@ glossary
terms:
  - slug: vector-space
    fa: فضای برداری
    en: vector space
    def_fa: "مجموعه‌ای با جمع و ضرب اسکالر"
    def_en: "A set with addition and scalar multiplication"
  - slug: span
    fa: پوشش
    en: span
@@@
"""


def test_glossary_block_imports_both_locales_and_round_trips(admin_api_client, course):
    from apps.content.management.commands.export_learning_bundle import export_bundle
    from apps.content.models import GlossaryTerm

    text = _text("valid-minimal").rstrip("\n") + "\n" + GLOSSARY
    preview = _post(admin_api_client, course, "preview", text).json()
    assert preview["ok"] is True
    assert preview["glossary"] == ["vector-space", "span"]
    r = _post(admin_api_client, course, "commit", text, acceptWarnings=True)
    assert r.status_code == 200
    fa = GlossaryTerm.objects.get(course__locale="fa", slug="vector-space")
    en = GlossaryTerm.objects.get(course__locale="en", slug="vector-space")
    assert (fa.term, fa.term_alt) == ("فضای برداری", "vector space")
    assert en.definition == "A set with addition and scalar multiplication"
    assert GlossaryTerm.objects.filter(slug="span").count() == 2
    exported = export_bundle(course)
    assert "@@@ glossary" in exported
    assert "def_en: A set with addition and scalar multiplication" in exported


def test_glossary_block_errors():
    from apps.composition.lmd_bundle import check_bundle

    head = "@@@ bundle\nversion: 2\ncourse: x\n@@@\n"
    bad = head + (
        "@@@ glossary\nterms:\n  - {slug: a, fa: الف, en: A}\n  - {slug: a, fa: ب, en: B}\n"
        "  - {slug: b, fa: ب}\n  - {slug: 'Bad Slug', fa: ج, en: C}\n@@@\n"
    )
    codes = sorted(e.code for e in check_bundle(bad).errors)
    assert codes == ["DUP_SLUG", "MISSING_FIELD", "MISSING_LOCALE"]
    assert check_bundle(head + "@@@ glossary\nterms: 3\n@@@\n").errors[0].code == "MISSING_FIELD"
