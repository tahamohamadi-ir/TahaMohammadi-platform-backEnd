"""Lesson lint (Learning v2 plan B1-03): teaching-quality warnings, never errors.

Rules are contract ``LMD-BUNDLE-V2.md`` section D. They apply to ``kind: lesson``
bodies only; callers decide that.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import yaml

from apps.composition.lmd import _CONTAINER_CLOSE, _CONTAINER_OPEN, _FENCE_OPEN, _LEAF

LINT_PREDICT_ENABLED = True  # the predict box exists since Learning v2 P3-02
MIN_QUIZZES = 3
MIN_QUIZ_TYPES = 2
MIN_CARDS = 3
MAX_PLAIN_RUN = 3
_NUMBERED = re.compile(r"^\s*\d+[.)]\s")
_ALT = re.compile(r"\b(alt|caption)\s*=")


@dataclass(frozen=True)
class LintIssue:
    code: str
    message: str
    line: int | None = None


def _walk(body: str):
    """Yield ('fence', lang, meta, data, line) / ('open', name, colons, line) /
    ('close', colons, line) / ('leaf', name, raw, line) / ('text', raw, line)."""
    lines = body.split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i]
        m = _FENCE_OPEN.match(raw)
        if m:
            marker = m.group(2)
            j = i + 1
            while j < len(lines):
                s = lines[j].strip()
                if s.startswith(marker[0] * len(marker)) and set(s) <= {marker[0]}:
                    break
                j += 1
            try:
                data = yaml.safe_load("\n".join(lines[i + 1 : j]))
            except yaml.YAMLError:
                data = None
            yield ("fence", m.group(3).lower(), m.group(4).strip(), data, i + 1)
            i = j + 1
            continue
        if _CONTAINER_CLOSE.match(raw):
            yield ("close", len(_CONTAINER_CLOSE.match(raw).group(1)), i + 1)
        elif _CONTAINER_OPEN.match(raw):
            om = _CONTAINER_OPEN.match(raw)
            yield ("open", om.group(2), len(om.group(1)), i + 1)
        elif _LEAF.match(raw):
            yield ("leaf", _LEAF.match(raw).group(1), raw, i + 1)
        else:
            yield ("text", raw, i + 1)
        i += 1


def lint_lesson(body: str) -> list[LintIssue]:
    issues: list[LintIssue] = []
    stack: list[dict] = []  # open containers: name, colons, line, flags
    quiz_types: list[str] = []
    cards = 0
    stage_widget = False
    has_pitfall = has_summary = has_predict = False
    plain_run = 0
    plain_start = 0
    long_text_lines: list[int] = []
    in_paragraph = False

    def break_run():
        nonlocal plain_run, in_paragraph
        plain_run = 0
        in_paragraph = False

    for event in _walk(body):
        kind = event[0]
        if kind == "fence":
            _, lang, meta, data, line = event
            break_run()
            if lang == "quiz" and isinstance(data, dict):
                quiz_types.append(str(data.get("type")))
            elif lang == "cards" and isinstance(data, list):
                cards += len(data)
            elif lang in ("diagram", "chart"):
                stage_widget = True  # a static figure also gives the lesson a picture
                if not (isinstance(data, dict) and (data.get("alt") or data.get("caption"))):
                    issues.append(
                        LintIssue("LINT_NO_ALT", f"{lang} needs 'alt' or 'caption'", line)
                    )
            elif lang == "widget":
                if any(c["name"] == "stage" for c in stack):
                    stage_widget = True
                if not (isinstance(data, dict) and (data.get("alt") or data.get("caption"))):
                    issues.append(LintIssue("LINT_NO_ALT", "widget needs 'alt' or 'caption'", line))
            continue
        if kind == "open":
            _, name, colons, line = event
            break_run()
            for c in stack:
                if name == "solution":
                    c["solution"] = c.get("solution", 0) + 1
                if name == "hint":
                    c["hint"] = True
            stack.append({"name": name, "colons": colons, "line": line})
            has_pitfall |= name == "pitfall"
            has_summary |= name == "summary"
            has_predict |= name == "predict"
            continue
        if kind == "close":
            _, colons, line = event
            break_run()
            # close the innermost container with this many colons
            for idx in range(len(stack) - 1, -1, -1):
                if stack[idx]["colons"] == colons:
                    closed = stack.pop(idx)
                    del stack[idx:]
                    _close_container(closed, stack, issues)
                    break
            continue
        if kind == "leaf":
            _, name, raw, line = event
            break_run()
            if name == "figure" and not _ALT.search(raw):
                issues.append(LintIssue("LINT_NO_ALT", "figure needs 'alt' or 'caption'", line))
            continue
        _, raw, line = event
        text = raw.strip()
        if any(c["name"] == "solution" for c in stack) and _NUMBERED.match(raw):
            for c in stack:
                if c["name"] == "solution":
                    c["numbered"] = True
        if not text:
            in_paragraph = False
            continue
        if stack or text.startswith(("#", "$$", "-", "*", "|", ">")) or _NUMBERED.match(raw):
            break_run()
            continue
        if not in_paragraph:
            in_paragraph = True
            plain_run += 1
            if plain_run == 1:
                plain_start = line
            if plain_run == MAX_PLAIN_RUN + 1:
                long_text_lines.append(plain_start)

    if not stage_widget:
        issues.append(LintIssue("LINT_NO_STAGE", "add a :::stage holding a widget"))
    if len(quiz_types) < MIN_QUIZZES:
        issues.append(
            LintIssue("LINT_FEW_QUIZ", f"{len(quiz_types)} quizzes; at least {MIN_QUIZZES}")
        )
    if len(set(quiz_types)) < MIN_QUIZ_TYPES:
        issues.append(LintIssue("LINT_QUIZ_VARIETY", f"use at least {MIN_QUIZ_TYPES} quiz types"))
    if not has_pitfall:
        issues.append(LintIssue("LINT_NO_PITFALL", "add a :::pitfall"))
    if not has_summary:
        issues.append(LintIssue("LINT_NO_SUMMARY", "add a :::summary"))
    if cards < MIN_CARDS:
        issues.append(LintIssue("LINT_FEW_CARDS", f"{cards} review cards; at least {MIN_CARDS}"))
    for line in long_text_lines:
        issues.append(
            LintIssue(
                "LINT_LONG_TEXT", f"more than {MAX_PLAIN_RUN} plain paragraphs in a row", line
            )
        )
    if LINT_PREDICT_ENABLED and not has_predict:
        issues.append(LintIssue("LINT_NO_PREDICT", "add a :::predict"))
    return issues


def _close_container(closed: dict, stack: list[dict], issues: list[LintIssue]) -> None:
    if closed["name"] == "solution":
        for c in stack:
            if c["name"] == "example" and closed.get("numbered"):
                c["numbered_solution"] = True
    if closed["name"] == "example" and not closed.get("numbered_solution"):
        issues.append(
            LintIssue(
                "LINT_NO_STEPS", "example needs a :::solution with a numbered list", closed["line"]
            )
        )
    if closed["name"] == "exercise" and not closed.get("hint"):
        issues.append(LintIssue("LINT_NO_HINT", "exercise needs a :::hint", closed["line"]))
