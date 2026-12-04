"""Single-use account tokens (ADR-0012 §8).

A token is 32 random bytes, url-safe encoded. Only its SHA-256 hash reaches the
database, so a database copy cannot be replayed; the plaintext lives for the
length of the request that mails it.
"""

from __future__ import annotations

import datetime
import hashlib
import secrets

from django.db import transaction
from django.utils import timezone

from apps.membership.models import Account, AccountToken, TokenPurpose

TOKEN_BYTES = 32

TTL = {
    TokenPurpose.VERIFY_EMAIL: datetime.timedelta(hours=24),
    TokenPurpose.RESET_PASSWORD: datetime.timedelta(hours=1),
    TokenPurpose.CHANGE_EMAIL: datetime.timedelta(hours=1),
}


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue(
    account: Account, purpose: str, *, payload: dict | None = None, replace: bool = True
) -> str:
    """Create a token and return the plaintext exactly once.

    ``replace`` marks this account's earlier unused tokens of the same purpose
    used, so a re-send invalidates the link it replaces.
    """
    raw = secrets.token_urlsafe(TOKEN_BYTES)
    now = timezone.now()
    with transaction.atomic():
        if replace:
            AccountToken.objects.filter(
                account=account, purpose=purpose, used_at__isnull=True
            ).update(used_at=now)
        AccountToken.objects.create(
            account=account,
            purpose=purpose,
            token_hash=hash_token(raw),
            payload=payload or {},
            expires_at=now + TTL[purpose],
        )
    return raw


def consume(raw: str, purpose: str) -> AccountToken | None:
    """Return the token row and mark it used, or None when it cannot be used.

    The update is conditional on ``used_at`` still being null, so two parallel
    requests cannot both consume one token.
    """
    if not raw:
        return None
    row = AccountToken.objects.filter(
        token_hash=hash_token(raw), purpose=purpose
    ).select_related("account").first()
    if row is None or not row.is_usable:
        return None
    now = timezone.now()
    claimed = AccountToken.objects.filter(pk=row.pk, used_at__isnull=True).update(used_at=now)
    if not claimed:
        return None
    row.used_at = now
    return row


def prune(now: datetime.datetime | None = None) -> int:
    """Delete tokens that expired more than a day ago."""
    cutoff = (now or timezone.now()) - datetime.timedelta(days=1)
    deleted, _ = AccountToken.objects.filter(expires_at__lt=cutoff).delete()
    return deleted
