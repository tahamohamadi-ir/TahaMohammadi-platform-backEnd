"""Lesson list: filter by course and name the course (ADMIN-UIR-09), plus
readable schema labels (ADMIN-UIR-12)."""

import pytest

from apps.api.admin_content import _label_for_key
from apps.content.models import Course, Lesson
from tests.test_admin_content_write import (  # noqa: F401 - shared fixtures
    admin_api_client,
    csrf_client,
    totp_device,
)


@pytest.fixture
def two_courses(db):
    for slug in ("calculus", "algebra"):
        course = Course.objects.create(locale="en", slug=slug, title=f"Course {slug}")
        Lesson.objects.create(
            course=course, locale="en", slug=f"{slug}-1", title=f"{slug} one", position=1
        )


def test_course_filter_returns_only_that_course(admin_api_client, two_courses):  # noqa: F811
    body = admin_api_client.get("/api/v1/admin/content/lesson?course=calculus").json()
    assert body["total"] == 1
    assert body["items"][0]["courseSlug"] == "calculus"
    assert body["items"][0]["courseTitle"] == "Course calculus"


def test_course_filter_is_lesson_only(admin_api_client, two_courses):  # noqa: F811
    response = admin_api_client.get("/api/v1/admin/content/article?course=calculus")
    assert response.status_code == 400


@pytest.mark.parametrize(
    ("key", "label"),
    [
        ("featuredImageId", "Featured image"),
        ("seoTitle", "SEO title"),
        ("readingTimeMinutes", "Reading time minutes"),
        ("id", "Id"),
    ],
)
def test_schema_labels_are_readable(key, label):
    assert _label_for_key(key) == label
