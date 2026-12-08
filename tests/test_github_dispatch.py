"""Learning v2 B1-07: public-site build requests through GitHub."""

from __future__ import annotations

import json
import urllib.error
from unittest import mock

import pytest

from apps.rebuild import github_dispatch

CFG = {"owner": "o", "repo": "r", "workflow": "deploy-production.yml", "token": "t0k"}


class _Resp:
    def __init__(self, body: bytes = b""):
        self.body = body

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_no_token_does_nothing(settings):
    settings.SITE_BUILD_DISPATCH = {**CFG, "token": ""}
    with mock.patch("urllib.request.urlopen") as urlopen:
        assert github_dispatch.request_site_build("x") is False
        assert github_dispatch.recent_site_builds() == {"configured": False, "runs": []}
    urlopen.assert_not_called()


def test_dispatch_starts_the_deploy_workflow(settings):
    settings.SITE_BUILD_DISPATCH = CFG
    with mock.patch("urllib.request.urlopen", return_value=_Resp()) as urlopen:
        assert github_dispatch.request_site_build("lesson a: draft->published") is True
    req = urlopen.call_args.args[0]
    assert req.full_url == (
        "https://api.github.com/repos/o/r/actions/workflows/deploy-production.yml/dispatches"
    )
    assert req.get_method() == "POST"
    assert req.headers["Authorization"] == "Bearer t0k"
    assert json.loads(req.data) == {"ref": "main"}
    assert urlopen.call_args.kwargs["timeout"] == 5


def test_network_error_is_swallowed(settings):
    settings.SITE_BUILD_DISPATCH = CFG
    with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
        assert github_dispatch.request_site_build("x") is False
        assert github_dispatch.recent_site_builds()["error"] is True


def test_recent_builds_shape(settings):
    settings.SITE_BUILD_DISPATCH = CFG
    payload = {
        "workflow_runs": [
            {
                "status": "completed",
                "conclusion": "success",
                "created_at": "2026-11-29T10:00:00Z",
                "html_url": "https://github.com/o/r/actions/runs/1",
                "event": "workflow_dispatch",
            }
        ]
    }
    with mock.patch("urllib.request.urlopen", return_value=_Resp(json.dumps(payload).encode())):
        data = github_dispatch.recent_site_builds()
    assert data["runs"][0]["conclusion"] == "success"


@pytest.mark.django_db(transaction=True)
def test_publishing_a_lesson_requests_a_build_after_commit(settings):
    from django.contrib.auth import get_user_model

    from apps.content.models import Course, Lesson
    from apps.content.services.lifecycle import transition_item

    settings.SITE_BUILD_DISPATCH = CFG
    course = Course.objects.create(locale="fa", slug="c", title="c", status="draft")
    lesson = Lesson.objects.create(course=course, locale="fa", slug="l", title="l")
    user = get_user_model().objects.create_user(
        username="a", email="a@example.com", password="x-Long-pass-1"
    )
    with mock.patch.object(github_dispatch, "request_site_build") as req:
        from django.db import transaction

        with transaction.atomic():
            transition_item(
                lesson,
                entity="lesson",
                to_status="published",
                reason="",
                scheduled_for=None,
                user=user,
                ip="127.0.0.1",
            )
            req.assert_not_called()
        req.assert_called_once()
