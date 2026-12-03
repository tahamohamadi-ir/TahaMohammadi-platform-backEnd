"""Member account mail. Honest about an unconfigured mail host (ADR-0012).

With ``EMAIL_HOST`` unset the caller gets ``EmailUnavailable`` and the endpoint
answers 503 instead of pretending a link was sent — the same rule the contact
endpoint already follows.
"""

from __future__ import annotations

import logging

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


class EmailUnavailable(RuntimeError):
    """The mail could not be handed over: no host configured, or sending failed.

    One exception for both cases on purpose. From the caller's side there is no
    useful difference — the link did not go out — and the endpoint must answer
    503 rather than 500 either way.
    """


# Locale -> (subject, body) templates. ``{link}`` is the only substitution, so a
# template can never leak another member's data.
TEMPLATES: dict[str, dict[str, tuple[str, str]]] = {
    "verify_email": {
        "fa": (
            "تأیید نشانی ایمیل",
            "برای تأیید نشانی ایمیل و فعال‌کردن حساب، این پیوند را باز کنید:\n\n{link}\n\n"
            "این پیوند ۲۴ ساعت اعتبار دارد. اگر شما این حساب را نساخته‌اید، این پیام را "
            "نادیده بگیرید.",
        ),
        "en": (
            "Confirm your email address",
            "Open this link to confirm your email address and activate your account:\n\n"
            "{link}\n\nThe link is valid for 24 hours. If you did not create this "
            "account, ignore this message.",
        ),
    },
    "account_exists": {
        "fa": (
            "حساب شما از قبل وجود دارد",
            "برای این نشانی ایمیل حساب وجود دارد. اگر گذرواژه را به یاد نمی‌آورید، از "
            "این پیوند بازنشانی کنید:\n\n{link}",
        ),
        "en": (
            "You already have an account",
            "An account already exists for this email address. If you do not remember "
            "the password, reset it here:\n\n{link}",
        ),
    },
    "reset_password": {
        "fa": (
            "بازنشانی گذرواژه",
            "برای تعیین گذرواژه تازه این پیوند را باز کنید:\n\n{link}\n\n"
            "این پیوند یک ساعت اعتبار دارد. اگر شما درخواست نکرده‌اید، کاری لازم نیست.",
        ),
        "en": (
            "Reset your password",
            "Open this link to set a new password:\n\n{link}\n\nThe link is valid for "
            "one hour. If you did not ask for it, no action is needed.",
        ),
    },
    "change_email": {
        "fa": (
            "تأیید نشانی ایمیل تازه",
            "برای جابه‌جایی حساب به این نشانی ایمیل، این پیوند را باز کنید:\n\n{link}\n\n"
            "این پیوند یک ساعت اعتبار دارد.",
        ),
        "en": (
            "Confirm your new email address",
            "Open this link to move your account to this email address:\n\n{link}\n\n"
            "The link is valid for one hour.",
        ),
    },
}


def mail_configured() -> bool:
    return bool(getattr(settings, "EMAIL_HOST", ""))


def send(kind: str, to_email: str, *, locale: str, link: str) -> None:
    """Send one account mail. Raises ``EmailUnavailable`` with no mail host."""
    if not mail_configured():
        logger.warning("membership mail %s requested without EMAIL_HOST", kind)
        raise EmailUnavailable(kind)
    bundle = TEMPLATES[kind]
    subject, body = bundle.get(locale) or bundle["en"]
    try:
        send_mail(
            subject,
            body.format(link=link),
            settings.DEFAULT_FROM_EMAIL,
            [to_email],
            fail_silently=False,
        )
    except Exception as exc:  # smtplib, DNS, socket, backend misconfiguration
        # Never log the address: the failure is about the host, not the person.
        logger.warning("membership mail %s failed to send: %s", kind, type(exc).__name__)
        raise EmailUnavailable(kind) from exc
