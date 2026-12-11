"""Cache-backed rate limits for the member surfaces (membership contract §6).

Same approach as the anonymous learning sync: the counter lives only in the
cache, so no identifier is persisted, and a cache outage fails open rather than
locking members out of their own progress.
"""

from __future__ import annotations

import hashlib

from django.core.cache import cache

# (limit, window seconds) per action name.
LIMITS: dict[str, tuple[int, int]] = {
    "register": (5, 3600),
    "login_ip": (10, 900),
    "login_email": (5, 900),
    "reset_ip": (5, 3600),
    "reset_account": (3, 3600),
    "verify_resend": (3, 3600),
    "email_change": (3, 3600),
    "progress_write": (120, 600),
    "avatar_upload": (5, 3600),
    "promo_redeem": (10, 3600),
    "promo_redeem_ip": (20, 3600),
    "promo_validate": (30, 600),
    "reward_redeem": (10, 3600),
    "public_member_profile": (60, 60),
}


def _key(action: str, scope: str) -> str:
    # The scope can be an email address, so it is hashed rather than stored.
    digest = hashlib.sha256(scope.encode("utf-8")).hexdigest()[:32]
    return f"mship:{action}:{digest}"


def allow(action: str, scope: str) -> bool:
    """Count one attempt; False once the action's limit is reached."""
    limit, window = LIMITS[action]
    key = _key(action, scope or "unknown")
    try:
        if cache.add(key, 1, timeout=window):
            return True
        return cache.incr(key) <= limit
    except Exception:
        return True


def reset(action: str, scope: str) -> None:
    """Forget an action's counter — called after a successful login."""
    try:
        cache.delete(_key(action, scope or "unknown"))
    except Exception:
        pass
