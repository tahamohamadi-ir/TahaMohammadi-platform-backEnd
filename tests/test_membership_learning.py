"""Member learning surface and the progress projection (ADR-0012 decision 4).

The progress document is the only write path; ``Enrollment`` and
``LessonCompletion`` are derived from it. These tests hold that boundary: the
concurrency contract on the document, what the projection makes of it, and that
``rebuild_member_projections`` reproduces the write path exactly.
"""

import json

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client
from django.utils import timezone

from apps.content.models import Course, LearningSync, Lesson, LifecycleStatus
from apps.membership.models import (
    Account,
    AccountState,
    Enrollment,
    EnrollmentState,
    LessonCompletion,
    MemberProgress,
    Membership,
    MembershipArea,
    MembershipState,
)
from apps.membership.projection import project_account

User = get_user_model()
STRONG = "correct-horse-battery-7"
NOW_MS = 1_765_000_000_000


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def course(slug="la", locale="fa", status=LifecycleStatus.PUBLISHED) -> Course:
    return Course.objects.create(
        locale=locale,
        slug=slug,
        title=f"Course {slug}",
        status=status,
        published_at=timezone.now() if status == LifecycleStatus.PUBLISHED else None,
    )


def lesson(parent, slug, position=0, status=LifecycleStatus.PUBLISHED) -> Lesson:
    return Lesson.objects.create(
        course=parent,
        locale=parent.locale,
        slug=slug,
        title=f"L {slug}",
        position=position,
        status=status,
        published_at=timezone.now() if status == LifecycleStatus.PUBLISHED else None,
    )


def make_account(email="reader@example.com", locale="fa") -> Account:
    user = User.objects.create_user(username=email.split("@")[0], email=email, password=STRONG)
    account = Account.objects.create(
        user=user, state=AccountState.ACTIVE, display_name="Reader", locale=locale
    )
    Membership.objects.create(account=account, area=MembershipArea.LEARNING)
    MemberProgress.objects.create(account=account, data={})
    account.mark_verified()
    return account


def document(lessons: dict, *, xp: int = 0, exams: dict | None = None) -> dict:
    return {
        "v": 2,
        "prefs": {},
        "lessons": lessons,
        "cards": {},
        "exams": exams or {},
        "game": {"xp": xp, "days": {}, "badges": {}},
    }


def done(quiz_at: int | None = None, ok: int = 0, wrong: int = 0) -> dict:
    quiz = {}
    for index in range(ok):
        quiz[f"q{index}"] = {"ok": True, "tries": 1, "at": quiz_at or NOW_MS}
    for index in range(wrong):
        quiz[f"w{index}"] = {"ok": False, "tries": 3, "at": quiz_at or NOW_MS}
    return {"seen": [0, 1], "done": True, "quiz": quiz}


@pytest.fixture
def account(db):
    return make_account()


@pytest.fixture
def api(account) -> Client:
    client = Client(enforce_csrf_checks=True)
    token = client.get("/api/account/csrf").json()["csrfToken"]
    client.defaults["HTTP_X_CSRFTOKEN"] = token
    assert (
        client.post(
            "/api/account/login",
            data=json.dumps({"email": account.user.email, "password": STRONG}),
            content_type="application/json",
        ).status_code
        == 200
    )
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get("/api/account/csrf").json()["csrfToken"]
    return client


def put(client, path, payload):
    return client.put(path, data=json.dumps(payload), content_type="application/json")


def post(client, path, payload):
    return client.post(path, data=json.dumps(payload), content_type="application/json")


# ---------------------------------------------------------------------------
# The document and its concurrency contract
# ---------------------------------------------------------------------------


def test_progress_read_starts_empty(api):
    body = api.get("/api/account/progress").json()

    assert body == {"rev": 1, "data": {}}


def test_progress_write_stores_the_document_and_bumps_the_revision(api, account):
    response = put(api, "/api/account/progress", {"rev": 1, "data": document({})})

    assert response.status_code == 200
    assert response.json() == {"rev": 2}
    assert MemberProgress.objects.get(account=account).data["v"] == 2


def test_a_stale_revision_is_refused_and_the_stored_copy_comes_back(api):
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()})})

    response = put(api, "/api/account/progress", {"rev": 1, "data": document({})})

    assert response.status_code == 409
    body = response.json()
    assert body["rev"] == 2
    # The client gets the newer copy to merge rather than losing it.
    assert body["data"]["lessons"]["la/one"]["done"] is True


def test_a_non_progress_body_is_refused(api):
    response = put(api, "/api/account/progress", {"rev": 1, "data": {"hello": "world"}})

    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_PROGRESS"


def test_an_oversized_document_is_refused(api):
    big = document({f"la/l{i}": done() for i in range(4000)})

    response = put(api, "/api/account/progress", {"rev": 1, "data": big})

    assert response.status_code == 413
    assert response.json()["code"] == "PAYLOAD_TOO_LARGE"


def test_progress_needs_a_session(db):
    bare = Client()

    assert bare.get("/api/account/progress").status_code == 401


def test_one_member_cannot_read_another_members_progress(api, db):
    other = make_account(email="other@example.com")
    MemberProgress.objects.filter(account=other).update(data=document({"la/secret": done()}))

    body = api.get("/api/account/progress").json()

    assert body["data"] == {}


# ---------------------------------------------------------------------------
# Projection
# ---------------------------------------------------------------------------


def test_a_write_projects_enrollment_and_completions(api, account):
    parent = course()
    lesson(parent, "one")
    lesson(parent, "two")

    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done(ok=2, wrong=1)})})

    enrollment = Enrollment.objects.get(account=account, course=parent)
    assert (enrollment.lessons_done, enrollment.lessons_total) == (1, 2)
    assert enrollment.state == EnrollmentState.ACTIVE
    assert enrollment.percent_complete == 50
    completion = LessonCompletion.objects.get(account=account)
    assert (completion.quiz_correct, completion.quiz_total) == (2, 3)
    assert completion.done_at is not None


def test_a_lesson_only_seen_is_not_a_completion(api, account):
    parent = course()
    lesson(parent, "one")

    put(
        api,
        "/api/account/progress",
        {"rev": 1, "data": document({"la/one": {"seen": [0], "done": False, "quiz": {}}})},
    )

    assert not LessonCompletion.objects.exists()
    enrollment = Enrollment.objects.get(account=account)
    assert enrollment.lessons_done == 0
    # Reading it is still activity, so the course shows up.
    assert enrollment.state == EnrollmentState.ACTIVE


def test_finishing_every_published_lesson_completes_the_enrollment(api, account):
    parent = course()
    lesson(parent, "one")
    lesson(parent, "two")

    put(
        api,
        "/api/account/progress",
        {"rev": 1, "data": document({"la/one": done(), "la/two": done()})},
    )

    enrollment = Enrollment.objects.get(account=account)
    assert enrollment.state == EnrollmentState.COMPLETED
    assert enrollment.completed_at is not None


def test_publishing_another_lesson_reopens_a_completed_enrollment_on_reprojection(api, account):
    parent = course()
    lesson(parent, "one")
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()})})
    assert Enrollment.objects.get().state == EnrollmentState.COMPLETED

    lesson(parent, "two")
    project_account(account)

    enrollment = Enrollment.objects.get()
    assert enrollment.state == EnrollmentState.ACTIVE
    assert (enrollment.lessons_done, enrollment.lessons_total) == (1, 2)


def test_a_draft_lesson_is_not_projected(api, account):
    parent = course()
    lesson(parent, "one")
    lesson(parent, "draft", status=LifecycleStatus.DRAFT)

    put(
        api,
        "/api/account/progress",
        {"rev": 1, "data": document({"la/one": done(), "la/draft": done()})},
    )

    assert LessonCompletion.objects.count() == 1
    enrollment = Enrollment.objects.get()
    assert (enrollment.lessons_done, enrollment.lessons_total) == (1, 1)


def test_a_key_matching_nothing_is_skipped_rather_than_guessed(api, account):
    response = put(
        api, "/api/account/progress", {"rev": 1, "data": document({"ghost/lesson": done()})}
    )

    assert response.status_code == 200
    assert not Enrollment.objects.exists()
    assert not LessonCompletion.objects.exists()


def test_a_lesson_key_resolves_to_the_members_own_locale(api, account):
    fa = course(slug="la", locale="fa")
    en = course(slug="la", locale="en")
    lesson(fa, "one")
    lesson(en, "one")

    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()})})

    assert LessonCompletion.objects.get().course_id == fa.pk
    assert not Enrollment.objects.filter(course=en).exists()


def test_the_projection_is_idempotent(api, account):
    parent = course()
    lesson(parent, "one")
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()})})

    before = Enrollment.objects.get().enrolled_at
    project_account(account)
    project_account(account)

    assert Enrollment.objects.count() == 1
    assert LessonCompletion.objects.count() == 1
    assert Enrollment.objects.get().enrolled_at == before


def test_rebuild_member_projections_reproduces_the_write_path(api, account):
    parent = course()
    lesson(parent, "one")
    lesson(parent, "two")
    put(
        api,
        "/api/account/progress",
        {"rev": 1, "data": document({"la/one": done(ok=1), "la/two": done()})},
    )
    expected = {
        "enrollments": sorted(
            Enrollment.objects.values_list("course_id", "state", "lessons_done", "lessons_total")
        ),
        "completions": sorted(
            LessonCompletion.objects.values_list("lesson_id", "quiz_correct", "quiz_total")
        ),
    }

    LessonCompletion.objects.all().delete()
    Enrollment.objects.all().update(lessons_done=0, state=EnrollmentState.ACTIVE)
    call_command("rebuild_member_projections")

    assert {
        "enrollments": sorted(
            Enrollment.objects.values_list("course_id", "state", "lessons_done", "lessons_total")
        ),
        "completions": sorted(
            LessonCompletion.objects.values_list("lesson_id", "quiz_correct", "quiz_total")
        ),
    } == expected


# ---------------------------------------------------------------------------
# Enrollment endpoints
# ---------------------------------------------------------------------------


def test_enroll_in_a_published_course(api, account):
    parent = course()
    lesson(parent, "one")

    response = post(api, "/api/account/learning/enroll", {"courseSlug": "la", "locale": "fa"})

    assert response.status_code == 201
    body = response.json()["enrollment"]
    assert (body["courseSlug"], body["lessonsTotal"], body["state"]) == ("la", 1, "active")


def test_enrolling_twice_is_refused(api):
    course()
    post(api, "/api/account/learning/enroll", {"courseSlug": "la", "locale": "fa"})

    response = post(api, "/api/account/learning/enroll", {"courseSlug": "la", "locale": "fa"})

    assert response.status_code == 409
    assert response.json()["code"] == "ALREADY_ENROLLED"


def test_enrolling_in_a_draft_course_is_a_404(api):
    course(status=LifecycleStatus.DRAFT)

    response = post(api, "/api/account/learning/enroll", {"courseSlug": "la", "locale": "fa"})

    assert response.status_code == 404


def test_enrolling_needs_a_learning_membership(api, account):
    course()
    Membership.objects.filter(account=account).update(state=MembershipState.SUSPENDED)

    response = post(api, "/api/account/learning/enroll", {"courseSlug": "la", "locale": "fa"})

    assert response.status_code == 403


def test_unenroll_archives_and_keeps_the_progress(api, account):
    parent = course()
    lesson(parent, "one")
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()})})

    response = post(api, "/api/account/learning/unenroll", {"courseSlug": "la", "locale": "fa"})

    assert response.status_code == 204
    assert Enrollment.objects.get().state == EnrollmentState.ARCHIVED
    assert LessonCompletion.objects.count() == 1


def test_an_archived_enrollment_stays_archived_through_reprojection(api, account):
    parent = course()
    lesson(parent, "one")
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()})})
    post(api, "/api/account/learning/unenroll", {"courseSlug": "la", "locale": "fa"})

    project_account(account)

    assert Enrollment.objects.get().state == EnrollmentState.ARCHIVED


def test_an_explicit_enrollment_without_progress_is_not_erased(api, account):
    parent = course()
    lesson(parent, "one")
    post(api, "/api/account/learning/enroll", {"courseSlug": "la", "locale": "fa"})

    put(api, "/api/account/progress", {"rev": 1, "data": document({})})

    assert Enrollment.objects.filter(course=parent).exists()


def test_enrollments_list_reports_progress(api):
    parent = course()
    lesson(parent, "one")
    lesson(parent, "two")
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()})})

    body = api.get("/api/account/learning/enrollments").json()

    assert len(body["enrollments"]) == 1
    assert body["enrollments"][0]["percentComplete"] == 50


# ---------------------------------------------------------------------------
# Claiming an anonymous code
# ---------------------------------------------------------------------------


def test_claiming_a_code_merges_its_progress_and_deletes_the_code(api, account):
    parent = course()
    lesson(parent, "one")
    lesson(parent, "two")
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": done()}, xp=50)})
    row = LearningSync.objects.create(
        code="ABCDEFGHJKMN",
        data=document({"la/two": done()}, xp=120),
        used_at=timezone.now(),
    )

    response = post(api, "/api/account/learning/claim-sync", {"code": "abcd-efgh-jkmn"})

    assert response.status_code == 200
    stored = MemberProgress.objects.get(account=account).data
    assert stored["lessons"]["la/one"]["done"] is True
    assert stored["lessons"]["la/two"]["done"] is True
    # The merge keeps the better of the two XP totals, as the client's does.
    assert stored["game"]["xp"] == 120
    assert not LearningSync.objects.filter(pk=row.pk).exists()
    assert Enrollment.objects.get().state == EnrollmentState.COMPLETED


def test_claiming_an_unknown_code_is_a_404(api):
    response = post(api, "/api/account/learning/claim-sync", {"code": "ABCDEFGHJKMN"})

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_a_claimed_code_cannot_be_claimed_twice(api):
    LearningSync.objects.create(code="ABCDEFGHJKMN", data=document({}), used_at=timezone.now())
    post(api, "/api/account/learning/claim-sync", {"code": "ABCDEFGHJKMN"})

    response = post(api, "/api/account/learning/claim-sync", {"code": "ABCDEFGHJKMN"})

    assert response.status_code == 404


def test_the_merge_keeps_a_correct_answer_over_a_wrong_one(api, account):
    wrong = {"seen": [0], "done": False, "quiz": {"q0": {"ok": False, "tries": 2, "at": 1}}}
    right = {"seen": [1], "done": True, "quiz": {"q0": {"ok": True, "tries": 1, "at": 2}}}
    put(api, "/api/account/progress", {"rev": 1, "data": document({"la/one": wrong})})
    LearningSync.objects.create(
        code="ABCDEFGHJKMN",
        data=document({"la/one": right}),
        used_at=timezone.now(),
    )

    post(api, "/api/account/learning/claim-sync", {"code": "ABCDEFGHJKMN"})

    entry = MemberProgress.objects.get(account=account).data["lessons"]["la/one"]
    assert entry["quiz"]["q0"]["ok"] is True
    assert entry["done"] is True
    assert entry["seen"] == [0, 1]


def test_the_anonymous_code_surface_still_works_untouched(db):
    bare = Client()

    created = bare.post(
        "/api/learning/sync",
        data=json.dumps({"data": document({})}),
        content_type="application/json",
    )

    assert created.status_code == 201
    assert LearningSync.objects.count() == 1
