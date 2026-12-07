"""MFA enforcement middleware for Django staff HTML under ``/staff/``.

Two-step sign-in is optional per account (owner decision 2026-12-07): it is
enforced only while the user has a confirmed TOTP device.

Policy for authenticated staff on ``/staff/`` paths:

- No confirmed TOTP device: allow.
- Confirmed device but session not OTP-verified: allow only login/logout;
  enrollment/QR paths are NOT exempt (prevents secret leakage via stale sessions).
- Confirmed device and ``request.user.otp_device`` set: allow.
- Non-``/staff/`` paths are never affected (SPA ``/admin/`` uses Ninja OTP).

SPA enrollment remains ``/admin/security`` + ``/api/v1/admin/auth/mfa/*``.
"""

from django.http import HttpResponseRedirect
from django_otp import user_has_device

STAFF_PREFIX = "/staff/"
LOGIN_PATH = "/staff/login/"
LOGOUT_PATH = "/staff/logout/"


def second_factor_satisfied(user) -> bool:
    """True when this session verified a code, or the user has two-step off."""
    if getattr(user, "otp_device", None) is not None:
        return True
    return not user_has_device(user, confirmed=True)


class MFAEnforcementMiddleware:
    """Require a verified code on ``/staff/`` HTML when two-step is on."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith(STAFF_PREFIX):
            return self.get_response(request)

        if not request.user.is_authenticated or not request.user.is_staff:
            return self.get_response(request)

        path = request.path
        # ADR-0012: a member session never reaches staff HTML, even for a staff
        # user, because the member login does no OTP. Send it to the staff
        # login so the privilege is re-established deliberately.
        if request.session.get("member_session") and path not in (LOGIN_PATH, LOGOUT_PATH):
            return HttpResponseRedirect(LOGIN_PATH + "?next=" + path)
        if path in (LOGIN_PATH, LOGOUT_PATH):
            return self.get_response(request)

        if second_factor_satisfied(request.user):
            return self.get_response(request)

        return HttpResponseRedirect(LOGIN_PATH + "?next=" + path)
