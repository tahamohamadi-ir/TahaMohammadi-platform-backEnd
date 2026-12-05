"""Staff gate for non-SPA Django views (preview, staff HTML)."""

from __future__ import annotations

from functools import wraps

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.http import HttpResponseForbidden, HttpResponseRedirect


def staff_otp_required(view_func):
    """Require authenticated, active staff.

    The OTP-session condition was removed by owner decision on 2026-12-05; the
    second factor is no longer enforced. The name and the call sites are left
    unchanged so restoring it is a one-function edit.

    Unauthenticated users redirect to ``LOGIN_URL`` (SPA or Django accounts login).
    """

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        user = request.user
        if not user.is_authenticated:
            return redirect_to_login(
                request.get_full_path(), login_url=settings.LOGIN_URL
            )
        if not user.is_staff or not user.is_active:
            return HttpResponseForbidden("Staff access required.")

        return view_func(request, *args, **kwargs)

    return _wrapped


def redirect_unauthenticated_to_login(request):
    """Helper for views that need an explicit redirect response."""
    return HttpResponseRedirect(
        f"{settings.LOGIN_URL}?next={request.get_full_path()}"
    )
