"""Staff-session boundary middleware for Django staff HTML under ``/staff/``.

Until 2026-12-05 this middleware also enforced the second factor: it pushed
staff without a confirmed TOTP device to enrollment and staff whose session was
not OTP-verified back to the login page. That enforcement was removed by owner
decision; a correct password is now the whole staff login.

What remains, and must stay, is the ADR-0012 privilege boundary: a session
created by the member login (``/api/account/login``) carries ``member_session``
and never reaches staff HTML, whatever the user's ``is_staff`` flag says.

Restoring the second factor means putting the TOTP branch back here (see git
history for this file) and re-enabling the checks in
``apps.api.admin_common._require_admin_otp`` and
``apps.security.decorators.staff_otp_required``.
"""

from django.http import HttpResponseRedirect

STAFF_PREFIX = "/staff/"
LOGIN_PATH = "/staff/login/"
LOGOUT_PATH = "/staff/logout/"
MFA_SETUP_PATH = "/staff/account/two-factor/"


class MFAEnforcementMiddleware:
    """Keep member sessions out of ``/staff/`` HTML."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request.path.startswith(STAFF_PREFIX):
            return self.get_response(request)

        if not request.user.is_authenticated or not request.user.is_staff:
            return self.get_response(request)

        path = request.path
        # ADR-0012: a member session never reaches staff HTML, even for a staff
        # user. Send it to the staff login so the privilege is re-established
        # deliberately.
        if request.session.get("member_session") and path not in (LOGIN_PATH, LOGOUT_PATH):
            return HttpResponseRedirect(LOGIN_PATH + "?next=" + path)

        return self.get_response(request)
