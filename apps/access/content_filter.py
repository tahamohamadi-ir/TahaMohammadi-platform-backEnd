"""Public content access filtering, redaction, and preview truncation (ADR-0014)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from django.http import HttpRequest
from ninja import Schema
from ninja.errors import HttpError

from apps.access.evaluator import (
    AccessDecision,
    AccessTarget,
    evaluate_access,
    evaluate_many,
)
from apps.access.guards import resolve_request_account
from apps.access.models import AccessMode, DeniedVisibility


class ContentAccessOut(Schema):
    """Per-item access metadata returned by public content APIs."""

    locked: bool = False
    accessMode: str = AccessMode.PUBLIC
    deniedVisibility: str = DeniedVisibility.SHOW_LOCKED
    previewMode: str = "summary"
    previewTruncated: bool = False
    reason: str = "public"


def access_out(
    decision: AccessDecision | None, *, preview_truncated: bool = False
) -> ContentAccessOut:
    if decision is None:
        return ContentAccessOut()
    return ContentAccessOut(
        locked=not decision.allowed,
        accessMode=decision.access_mode,
        deniedVisibility=decision.denied_visibility,
        previewMode=decision.preview_mode,
        previewTruncated=preview_truncated,
        reason=decision.reason,
    )


def request_actor(request: HttpRequest | None) -> tuple[Any, Any]:
    """Return ``(account, user)`` respecting ``member_session`` privilege separation."""
    if request is None:
        return None, None
    account = resolve_request_account(request)
    is_member_session = bool(
        getattr(request, "session", None) is not None and request.session.get("member_session")
    )
    user = None if is_member_session else getattr(request, "user", None)
    return account, user


def _is_fence_marker(line: str) -> str | None:
    stripped = line.lstrip()
    for token in ("```", "~~~", ":::"):
        if stripped.startswith(token):
            return token
    return None


def truncate_markdown_blocks(markdown: str, max_blocks: int) -> tuple[str, bool]:
    """Return up to ``max_blocks`` top-level Markdown blocks, keeping fences intact."""
    text = str(markdown or "")
    if not text.strip():
        return text, False
    limit = max(1, int(max_blocks or 1))
    blocks: list[str] = []
    current: list[str] = []
    fence_open: str | None = None

    for line in text.splitlines():
        marker = _is_fence_marker(line)
        if fence_open is not None:
            current.append(line)
            if marker == fence_open and line.strip() == fence_open:
                fence_open = None
            continue
        if marker is not None:
            current.append(line)
            fence_open = marker
            continue
        if line.strip() == "":
            if current:
                blocks.append("\n".join(current))
                current = []
        else:
            current.append(line)

    if current:
        blocks.append("\n".join(current))

    if len(blocks) <= limit:
        return text, False
    return "\n\n".join(blocks[:limit]), True


def truncate_story_dict(story: dict | None, max_blocks: int) -> tuple[dict | None, bool]:
    """Truncate a serialized story document to at most ``max_blocks`` blocks."""
    if not isinstance(story, dict):
        return story, False
    sections = story.get("sections")
    if not isinstance(sections, list):
        return story, False
    limit = max(1, int(max_blocks or 1))
    remaining = limit
    new_sections: list[dict] = []
    truncated = False
    for section in sections:
        if not isinstance(section, dict):
            continue
        blocks = section.get("blocks")
        if not isinstance(blocks, list):
            new_sections.append(dict(section))
            continue
        if remaining <= 0:
            if blocks:
                truncated = True
            continue
        if len(blocks) > remaining:
            new_section = dict(section)
            new_section["blocks"] = list(blocks[:remaining])
            new_sections.append(new_section)
            remaining = 0
            truncated = True
        else:
            new_sections.append(dict(section))
            remaining -= len(blocks)
    if not truncated:
        return story, False
    out = dict(story)
    out["sections"] = new_sections
    return out, True


def is_hidden_for_decision(decision: AccessDecision | None) -> bool:
    return (
        decision is not None
        and not decision.allowed
        and decision.denied_visibility == DeniedVisibility.HIDE
    )


def mark_private_response(request: HttpRequest | None, response: Any, *, restricted: bool) -> None:
    """Prevent shared proxies/CDNs from caching personalized or restricted responses."""
    if response is None or not hasattr(response, "__setitem__"):
        return
    is_auth = bool(
        request is not None and getattr(getattr(request, "user", None), "is_authenticated", False)
    )
    if is_auth or restricted:
        response["Cache-Control"] = "private, no-store"
        existing_vary = response.get("Vary", "") if hasattr(response, "get") else ""
        if "Cookie" not in existing_vary:
            response["Vary"] = f"{existing_vary}, Cookie".strip(", ") if existing_vary else "Cookie"


def attach_access(obj: Any, decision: AccessDecision, *, preview_truncated: bool = False) -> Any:
    """Attach ephemeral ``_access_decision`` metadata when possible."""
    try:
        obj._access_decision = decision
        obj._access_preview_truncated = preview_truncated
    except AttributeError:
        pass
    return obj


def filter_items_for_request(
    request: HttpRequest | None,
    target_type: str,
    items: list[Any],
    key_fn: Callable[[Any], str],
    chapter_key_fn: Callable[[Any], str | None] | None = None,
) -> tuple[list[Any], dict[str, AccessDecision], bool]:
    """Evaluate access for a list of items, dropping unauthorized ``hide`` items.

    Returns ``(visible_items, decisions_by_key, has_restricted)``.
    """
    if not items:
        return [], {}, False
    account, user = request_actor(request)
    targets = [
        AccessTarget(
            target_type=target_type,
            target_key=key_fn(item),
            chapter_key=chapter_key_fn(item) if chapter_key_fn else None,
        )
        for item in items
    ]
    decisions = evaluate_many(account, targets, user=user)
    visible: list[Any] = []
    by_key: dict[str, AccessDecision] = {}
    has_restricted = False
    for item, decision in zip(items, decisions, strict=True):
        by_key[decision.target_key] = decision
        if decision.access_mode != AccessMode.PUBLIC or not decision.allowed:
            has_restricted = True
        if is_hidden_for_decision(decision):
            continue
        attach_access(item, decision)
        visible.append(item)
    return visible, by_key, has_restricted


def check_detail_access(
    request: HttpRequest | None,
    target_type: str,
    target_key: str,
    *,
    chapter_key: str | None = None,
    not_found_message: str = "not found",
) -> AccessDecision:
    """Evaluate detail access; raise HTTP 404 when denied with ``denied_visibility='hide'``."""
    account, user = request_actor(request)
    decision = evaluate_access(account, target_type, target_key, user=user, chapter_key=chapter_key)
    if is_hidden_for_decision(decision):
        raise HttpError(404, not_found_message)
    return decision
