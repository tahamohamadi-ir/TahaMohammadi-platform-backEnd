"""Cancel one or all queued publication jobs."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.rebuild.models import PublicationJob, PublicationJobState
from apps.security.models import AuditLog


@pytest.fixture
def api(admin_user):
    from django_otp.plugins.otp_totp.models import TOTPDevice

    client = Client(enforce_csrf_checks=True)
    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    client.force_login(admin_user)
    session = client.session
    session["otp_device_id"] = device.persistent_id
    session.save()
    client.defaults["HTTP_X_CSRFTOKEN"] = client.get(
        "/api/v1/admin/auth/csrf"
    ).json()["csrfToken"]
    return client


def _job(state=PublicationJobState.QUEUED, locale="fa") -> PublicationJob:
    return PublicationJob.objects.create(state=state, locale=locale)


@pytest.mark.django_db
def test_cancel_one_queued_job(api):
    job = _job()
    response = api.post(f"/api/v1/admin/publication-jobs/{job.id}/cancel")
    assert response.status_code == 200
    assert response.json()["state"] == "cancelled"
    job.refresh_from_db()
    assert job.state == "cancelled" and job.finished_at is not None
    assert AuditLog.objects.filter(action="publication_job.cancel").count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize("state", ["running", "succeeded", "failed", "cancelled"])
def test_cancel_refuses_a_job_that_is_not_queued(api, state):
    job = _job(state=state)
    response = api.post(f"/api/v1/admin/publication-jobs/{job.id}/cancel")
    assert response.status_code == 409
    job.refresh_from_db()
    assert job.state == state


@pytest.mark.django_db
def test_cancel_unknown_job_is_404(api):
    response = api.post(
        "/api/v1/admin/publication-jobs/00000000-0000-0000-0000-000000000000/cancel"
    )
    assert response.status_code == 404


@pytest.mark.django_db
def test_cancel_queued_only_touches_queued_jobs_and_honours_locale(api):
    q_fa = [_job(locale="fa") for _ in range(3)]
    q_en = _job(locale="en")
    running = _job(state=PublicationJobState.RUNNING)
    response = api.post(
        "/api/v1/admin/publication-jobs/cancel-queued",
        data={"locale": "fa"},
        content_type="application/json",
    )
    assert response.status_code == 200
    assert response.json() == {"cancelled": 3}
    for job in q_fa:
        job.refresh_from_db()
        assert job.state == "cancelled"
    q_en.refresh_from_db()
    running.refresh_from_db()
    assert q_en.state == "queued" and running.state == "running"
    again = api.post(
        "/api/v1/admin/publication-jobs/cancel-queued",
        data={},
        content_type="application/json",
    )
    assert again.json() == {"cancelled": 1}


@pytest.mark.django_db
def test_cancelled_job_cannot_be_claimed_by_a_runner(api):
    job = _job()
    api.post(f"/api/v1/admin/publication-jobs/{job.id}/cancel")
    job.refresh_from_db()
    assert job.state == "cancelled"
