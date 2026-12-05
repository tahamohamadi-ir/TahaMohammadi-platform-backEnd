"""Admin login form. The TOTP / recovery-code second factor is disabled."""

from django import forms
from django.contrib.auth.forms import AuthenticationForm
from django.utils.translation import gettext_lazy as _
from django_otp.forms import OTPAuthenticationFormMixin


class OTPLoginForm(OTPAuthenticationFormMixin, AuthenticationForm):
    """Password-only staff login.

    The second factor was disabled by owner decision on 2026-12-05. The OTP
    fields stay declared (and ignored) so the template, the URL wiring and any
    posted form keep working, and so restoring the requirement only means
    putting the ``clean`` body back. ``OTPAuthenticationFormMixin`` is kept for
    the same reason; none of its checks run now.
    """

    otp_device = forms.CharField(required=False, widget=forms.Select)
    otp_token = forms.CharField(
        label=_("Authentication code"),
        required=False,
        max_length=40,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "text",
                "placeholder": _("Authenticator or recovery code"),
            }
        ),
    )
    otp_challenge = forms.CharField(required=False)

    def clean(self):
        # No second-factor check: a correct password is the whole login.
        return super().clean()


class TOTPConfirmForm(forms.Form):
    """Confirm an unconfirmed TOTP device with a current authenticator code."""

    otp_token = forms.CharField(
        label=_("Authentication code"),
        min_length=6,
        max_length=8,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "numeric",
                "autofocus": True,
            }
        ),
    )


class MFAConfirmForm(forms.Form):
    """Confirm regenerate/disable with authenticator or recovery code."""

    otp_token = forms.CharField(
        label=_("Authentication or recovery code"),
        min_length=6,
        max_length=40,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "one-time-code",
                "inputmode": "text",
                "autofocus": True,
            }
        ),
    )
