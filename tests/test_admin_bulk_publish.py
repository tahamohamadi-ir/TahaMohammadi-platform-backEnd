"""Bulk publish (selected ids or all drafts in batches) + own password change."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.content.models import Landing
from apps.security.models import AuditLog


@pytest.fixture
def csrf_client():
    return Client(enforce_csrf_checks=True)


@pytest.fixture
def api(csrf_client, admin_user):
    from django_otp.plugins.otp_totp.models import TOTPDevice

    device = TOTPDevice.objects.create(user=admin_user, name="default", confirmed=True)
    csrf_client.force_login(admin_user)
    session = csrf_client.session
    session["otp_device_id"] = device.persistent_id
    session.save()
    token = csrf_client.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    csrf_client.defaults["HTTP_X_CSRFTOKEN"] = token
    return csrf_client


def _landing(slug: str, status: str = "draft", locale: str = "en") -> Landing:
    return Landing.objects.create(
        locale=locale, slug=slug, title=slug.title(), status=status
    )


def _post(api, body):
    return api.post(
        "/api/v1/admin/content/landing/bulk-publish",
        data=body,
        content_type="application/json",
    )


@pytest.mark.django_db
def test_bulk_publish_selected_publishes_and_skips_invalid(api):
    a = _landing("bp-a")
    b = _landing("bp-b", status="review")
    c = _landing("bp-c", status="archived")
    response = _post(api, {"ids": [a.pk, b.pk, c.pk, 999999]})
    assert response.status_code == 200
    body = response.json()
    assert body["published"] == 2
    assert body["skipped"] == 2
    assert set(body["ids"]) == {a.pk, b.pk}
    for row in (a, b, c):
        row.refresh_from_db()
    assert a.status == "published" and a.published_at is not None
    assert b.status == "published"
    assert c.status == "archived"
    assert AuditLog.objects.filter(action="lifecycle.bulk_publish").count() == 1
    assert AuditLog.objects.filter(action="lifecycle.draft->published").count() == 1


@pytest.mark.django_db
def test_bulk_publish_all_runs_in_batches_and_respects_filters(api, monkeypatch):
    import apps.api.admin_content as module

    monkeypatch.setattr(module, "BULK_PUBLISH_BATCH", 2)
    rows = [_landing(f"all-{i}") for i in range(5)]
    fa = _landing("all-fa", locale="fa")
    seen = 0
    after = 0
    for _ in range(5):
        body = _post(api, {"all": True, "locale": "en", "afterId": after}).json()
        seen += body["published"]
        after = body["nextAfterId"]
        if body["done"]:
            break
    assert seen == 5
    assert body["done"] is True
    for row in rows:
        row.refresh_from_db()
        assert row.status == "published"
    fa.refresh_from_db()
    assert fa.status == "draft"


@pytest.mark.django_db
def test_bulk_publish_requires_ids_or_all_and_caps_ids(api):
    assert _post(api, {}).status_code == 400
    assert _post(api, {"ids": list(range(1, 102))}).status_code == 400


@pytest.mark.django_db
def test_bulk_publish_requires_csrf_and_otp(admin_user):
    anonymous = Client(enforce_csrf_checks=True)
    response = anonymous.post(
        "/api/v1/admin/content/landing/bulk-publish",
        data={"ids": [1]},
        content_type="application/json",
    )
    assert response.status_code in (401, 403)


@pytest.mark.django_db
def test_change_password_success_keeps_session(api, admin_user):
    admin_user.set_password("Old-passphrase-12345")
    admin_user.save()
    api.force_login(admin_user)
    token = api.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    api.defaults["HTTP_X_CSRFTOKEN"] = token
    response = api.post(
        "/api/v1/admin/auth/change-password",
        data={
            "currentPassword": "Old-passphrase-12345",
            "newPassword": "A-much-longer-new-passphrase-77",
        },
        content_type="application/json",
    )
    assert response.status_code == 200
    admin_user.refresh_from_db()
    assert admin_user.check_password("A-much-longer-new-passphrase-77")
    assert api.get("/api/v1/admin/auth/me").status_code == 200
    assert AuditLog.objects.filter(action="password.change").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("current", "new", "fragment"),
    [
        ("wrong-current", "A-much-longer-new-passphrase-77", "current password"),
        ("Old-passphrase-12345", "Old-passphrase-12345", "differ"),
        ("Old-passphrase-12345", "short", "short"),
    ],
)
def test_change_password_rejections(api, admin_user, current, new, fragment):
    admin_user.set_password("Old-passphrase-12345")
    admin_user.save()
    api.force_login(admin_user)
    token = api.get("/api/v1/admin/auth/csrf").json()["csrfToken"]
    api.defaults["HTTP_X_CSRFTOKEN"] = token
    response = api.post(
        "/api/v1/admin/auth/change-password",
        data={"currentPassword": current, "newPassword": new},
        content_type="application/json",
    )
    assert response.status_code == 400
    assert fragment in response.json()["message"].lower()
    admin_user.refresh_from_db()
    assert admin_user.check_password("Old-passphrase-12345")


@pytest.mark.django_db
def test_bulk_publish_queues_one_job_per_locale_not_per_row(api):
    from apps.rebuild.models import PublicationJob

    rows = [_landing(f"job-en-{i}") for i in range(3)] + [
        _landing("job-fa-0", locale="fa")
    ]
    before = PublicationJob.objects.count()
    response = _post(api, {"ids": [row.pk for row in rows]})
    assert response.json()["published"] == 4
    created = PublicationJob.objects.count() - before
    assert created == 2
    assert set(
        PublicationJob.objects.order_by("-created_at")[:2].values_list(
            "locale", flat=True
        )
    ) == {"en", "fa"}
