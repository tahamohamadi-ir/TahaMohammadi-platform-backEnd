"""Public-site build requests through GitHub (Learning v2 plan B1-07).

``request_site_build`` starts the public site's production workflow
(``workflow_dispatch``), which rebuilds and deploys the static site. The token
needs only "Actions: write" on that repository, never write access to its code.
``recent_site_builds`` reads that workflow's latest
runs for the admin status bar. Both are no-ops without a token, use a 5 s
timeout, never retry and never raise: a failed request must not fail a publish.
"""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request

from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)
API = "https://api.github.com"
TIMEOUT = 5


def _config() -> dict:
    return dict(getattr(settings, "SITE_BUILD_DISPATCH", {}) or {})


def _request(method: str, path: str, token: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(  # noqa: S310 - fixed https host
        f"{API}{path}",
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "tahamohamadi-cms",
            **({"Content-Type": "application/json"} if data else {}),
        },
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310
        raw = resp.read()
    return json.loads(raw) if raw else None


def request_site_build(reason: str) -> bool:
    cfg = _config()
    token = cfg.get("token")
    if not token:
        logger.info("site build not requested (no token): %s", reason)
        return False
    try:
        _request(
            "POST",
            f"/repos/{cfg['owner']}/{cfg['repo']}/actions/workflows/{cfg['workflow']}/dispatches",
            token,
            {"ref": "main"},
        )
    except (urllib.error.URLError, OSError, ValueError):
        logger.exception("site build request failed: %s", reason)
        return False
    logger.info("site build requested: %s", reason)
    return True


def request_site_build_on_commit(reason: str) -> None:
    """Request a build after the current transaction commits (nothing on rollback).

    Bursts are coalesced by the workflow's concurrency group, not here.
    """
    transaction.on_commit(lambda: request_site_build(reason))


def recent_site_builds(limit: int = 5) -> dict:
    cfg = _config()
    token = cfg.get("token")
    if not token:
        return {"configured": False, "runs": []}
    try:
        data = _request(
            "GET",
            f"/repos/{cfg['owner']}/{cfg['repo']}/actions/workflows/{cfg['workflow']}"
            f"/runs?per_page={limit}",
            token,
        )
    except (urllib.error.URLError, OSError, ValueError):
        logger.exception("site build status request failed")
        return {"configured": True, "error": True, "runs": []}
    runs = [
        {
            "status": run.get("status"),
            "conclusion": run.get("conclusion"),
            "createdAt": run.get("created_at"),
            "htmlUrl": run.get("html_url"),
            "event": run.get("event"),
        }
        for run in (data or {}).get("workflow_runs", [])[:limit]
    ]
    return {"configured": True, "runs": runs}
