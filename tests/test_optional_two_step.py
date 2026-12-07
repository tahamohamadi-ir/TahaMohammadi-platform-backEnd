"""Two-step sign-in is optional per account (owner decision 2026-12-07)."""

import pytest
from django.test import Client

SUMMARY = "/api/v1/admin/dashboard/summary"
PROFILE = "/api/admin/profiles/en/about"


def _signed_in(user, **session_values):
    client = Client()
    client.force_login(user)
    if session_values:
        session = client.session
        session.update(session_values)
        session.save()
    return client


@pytest.mark.django_db
def test_password_session_is_enough_while_two_step_is_off(admin_user):
    assert _signed_in(admin_user).get(SUMMARY).status_code == 200


@pytest.mark.django_db
def test_code_is_required_while_two_step_is_on(admin_user, two_step_on):
    response = _signed_in(admin_user).get(SUMMARY)
    assert response.status_code == 403
    assert response.json()["code"] == "OTP_REQUIRED"


@pytest.mark.django_db
@pytest.mark.parametrize("url", [SUMMARY, PROFILE])
def test_member_session_never_reaches_admin(admin_user, url):
    response = _signed_in(admin_user, member_session=True).get(url)
    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN"
