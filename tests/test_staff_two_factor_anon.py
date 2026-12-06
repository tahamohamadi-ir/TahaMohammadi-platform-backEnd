"""Signed-out visitors to the staff 2FA pages are sent to the staff login."""

from __future__ import annotations

import pytest
from django.test import Client

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "path",
    ["/staff/account/two-factor/", "/staff/account/two-factor/recovery-codes/"],
)
def test_signed_out_redirects_to_staff_login(path):
    response = Client().get(path)
    assert response.status_code == 302
    assert response["Location"].startswith("/staff/login/")
