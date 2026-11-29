"""Lesson Markdown (LMD v1) structural validator — Learning plan §4 / B-L02.

The public site compiles LMD to HTML at build time. The backend only stores the
text and rejects documents the compiler could not render faithfully: unknown
directives, unbalanced containers, malformed YAML blocks, duplicate ids and
missing media. Validation is fail-closed and reports 1-based line numbers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import yaml

LMD_MAX_LENGTH = 80_000

CONTAINERS = frozenset(
    {
        "intuition",
        "definition",
        "theorem",
        "proof",
        "example",
        "pitfall",
        "note",
        "summary",
        "xray",
        "stage",
        "depth",
        "level",
        "exercise",
        "hint",
        "solution",
        "feynman",
    }
)
LEAVES = frozenset({"figure"})
TEXT_DIRECTIVES = frozenset({"en", "term"})
FENCES = frozenset({"quiz", "cards", "widget", "conceptmap"})
WIDGETS = frozenset(
    {
        "plot",
        "formula",
        "matrix2d",
        "vectors",
        "lines",
        "rowops",
        "hotspot",
        "gridworld",
        "payoff",
        "consensus",
        "lif",
        "brainmap",
        "signal",
    }
)
QUIZ_TYPES = frozenset(
    {"mcq", "multi", "tf", "numeric", "vector", "matrix", "order", "match", "text"}
)
_NEEDS_ANSWER = frozenset({"mcq", "multi", "tf", "numeric", "vector", "matrix", "order"})
_NEEDS_CHOICES = frozenset({"mcq", "multi", "order"})
# Known to the format but not rendered by the public site yet (Learning v2
# plan F-06): rejected until P3-01 implements them, so no lesson ships a
# quiz the reader cannot show.
UNSUPPORTED_QUIZ_TYPES = frozenset({"order", "match"})

_FENCE_OPEN = re.compile(r"^(\s{0,3})(`{3,}|~{3,})\s*([^\s`]*)\s*(.*)$")
_CONTAINER_OPEN = re.compile(r"^\s{0,3}(:{3,})\s*([A-Za-z][\w-]*)")
_CONTAINER_CLOSE = re.compile(r"^\s{0,3}(:{3,})\s*$")
_LEAF = re.compile(r"^\s{0,3}::([A-Za-z][\w-]*)(?:\[[^\]]*\])?(?:\{([^}]*)\})?\s*$")
_TEXT_DIRECTIVE = re.compile(r"(?<![:\w\\]):([A-Za-z][\w-]*)\[")
_MEDIA_ATTR = re.compile(r"\bmedia\s*=\s*\"?(\d+)\"?")
_INLINE_CODE = re.compile(r"`[^`]*`")
_DISPLAY_MATH = re.compile(r"\$\$.*?\$\$", re.S)
_INLINE_MATH = re.compile(r"(?<!\\)\$[^$\n]+?(?<!\\)\$")


@dataclass(frozen=True)
class LmdIssue:
    line: int
    code: str
    message: str

    def __str__(self) -> str:
        return f"line {self.line}: {self.code}: {self.message}"


def _strip_math(text: str) -> str:
    text = _INLINE_CODE.sub("", text)
    text = _DISPLAY_MATH.sub("", text)
    return _INLINE_MATH.sub("", text)


def _check_quiz(data, line: int, ids: dict[str, int], issues: list[LmdIssue]) -> None:
    if not isinstance(data, dict):
        issues.append(LmdIssue(line, "yaml-error", "quiz must be a mapping"))
        return
    for key in ("id", "type", "prompt"):
        if key not in data or data[key] in (None, ""):
            issues.append(LmdIssue(line, "quiz-missing-field", f"quiz needs '{key}'"))
    qtype = data.get("type")
    if qtype is not None and qtype not in QUIZ_TYPES:
        issues.append(LmdIssue(line, "quiz-bad-type", f"unknown quiz type '{qtype}'"))
        return
    if qtype in UNSUPPORTED_QUIZ_TYPES:
        issues.append(
            LmdIssue(line, "quiz-unsupported", f"quiz type '{qtype}' is not supported yet")
        )
        return
    if qtype in _NEEDS_ANSWER and "answer" not in data:
        issues.append(LmdIssue(line, "quiz-missing-field", "quiz needs 'answer'"))
    if qtype in _NEEDS_CHOICES and not isinstance(data.get("choices"), list):
        issues.append(LmdIssue(line, "quiz-missing-field", "quiz needs a 'choices' list"))
    if qtype == "match" and not isinstance(data.get("pairs"), list):
        issues.append(LmdIssue(line, "quiz-missing-field", "match quiz needs a 'pairs' list"))
    if qtype == "text" and not data.get("model_answer"):
        issues.append(LmdIssue(line, "quiz-missing-field", "text quiz needs 'model_answer'"))
    _register_id(data.get("id"), line, ids, issues)


def _check_cards(data, line: int, ids: dict[str, int], issues: list[LmdIssue]) -> None:
    if not isinstance(data, list) or not data:
        issues.append(LmdIssue(line, "yaml-error", "cards must be a non-empty list"))
        return
    for card in data:
        if not isinstance(card, dict) or not card.get("id") or not card.get("q"):
            issues.append(LmdIssue(line, "card-missing-field", "each card needs 'id' and 'q'"))
            continue
        q = str(card.get("q"))
        if not card.get("a") and "{{" not in q:
            issues.append(LmdIssue(line, "card-missing-field", "a card needs 'a' or a {{cloze}}"))
        _register_id(card.get("id"), line, ids, issues)


def _check_widget(name: str, data, line: int, ids: dict[str, int], issues: list[LmdIssue]) -> None:
    if name not in WIDGETS:
        issues.append(LmdIssue(line, "unknown-widget", f"unknown widget '{name or '(none)'}'"))
        return
    if not isinstance(data, dict):
        issues.append(LmdIssue(line, "yaml-error", "widget config must be a mapping"))
        return
    if not data.get("id"):
        issues.append(LmdIssue(line, "widget-missing-id", "widget needs 'id'"))
        return
    _register_id(data.get("id"), line, ids, issues)


def _check_conceptmap(data, line: int, issues: list[LmdIssue]) -> None:
    if not isinstance(data, dict) or not isinstance(data.get("nodes"), list):
        issues.append(LmdIssue(line, "yaml-error", "conceptmap needs a 'nodes' list"))


def _register_id(value, line: int, ids: dict[str, int], issues: list[LmdIssue]) -> None:
    if value in (None, ""):
        return
    key = str(value)
    if key in ids:
        issues.append(LmdIssue(line, "duplicate-id", f"id '{key}' already used on line {ids[key]}"))
    else:
        ids[key] = line


def validate_lmd(body: str, media_exists=None) -> list[LmdIssue]:
    """Return every structural issue in ``body`` (empty list when valid).

    ``media_exists`` is an optional callable taking a media pk and returning
    whether it can be referenced; without it, media ids are not checked.
    """
    issues: list[LmdIssue] = []
    if not isinstance(body, str):
        return [LmdIssue(1, "bad-type", "body must be text")]
    if len(body) > LMD_MAX_LENGTH:
        issues.append(LmdIssue(1, "too-long", f"at most {LMD_MAX_LENGTH} characters"))

    ids: dict[str, int] = {}
    stack: list[tuple[int, str, int]] = []  # (colons, name, line)
    lines = body.splitlines()
    prose: list[str] = []
    i = 0
    while i < len(lines):
        raw = lines[i]
        lineno = i + 1
        fence = _FENCE_OPEN.match(raw)
        if fence:
            marker, info, rest = fence.group(2), fence.group(3).lower(), fence.group(4).strip()
            content: list[str] = []
            j = i + 1
            closed = False
            while j < len(lines):
                stripped = lines[j].strip()
                if stripped.startswith(marker[0] * len(marker)) and set(stripped) <= {marker[0]}:
                    closed = True
                    break
                content.append(lines[j])
                j += 1
            if not closed:
                issues.append(LmdIssue(lineno, "unclosed-fence", "code fence is never closed"))
            if info in FENCES:
                try:
                    data = yaml.safe_load("\n".join(content))
                except yaml.YAMLError as exc:
                    mark = getattr(exc, "problem_mark", None)
                    at = lineno + 1 + (mark.line if mark is not None else 0)
                    issues.append(LmdIssue(at, "yaml-error", str(getattr(exc, "problem", exc))))
                else:
                    if info == "quiz":
                        _check_quiz(data, lineno, ids, issues)
                    elif info == "cards":
                        _check_cards(data, lineno, ids, issues)
                    elif info == "widget":
                        _check_widget(rest.split()[0] if rest else "", data, lineno, ids, issues)
                    else:
                        _check_conceptmap(data, lineno, issues)
            i = j + 1
            continue

        if re.match(r"^#\s", raw):
            issues.append(
                LmdIssue(lineno, "heading-h1", "use ## for steps; the lesson title is a field")
            )

        close = _CONTAINER_CLOSE.match(raw)
        if close:
            colons = len(close.group(1))
            if not stack:
                issues.append(
                    LmdIssue(lineno, "unbalanced-container", "closing ':::' with nothing open")
                )
            else:
                while stack and stack[-1][0] <= colons:
                    stack.pop()
                    break
            i += 1
            continue
        opener = _CONTAINER_OPEN.match(raw)
        if opener:
            name = opener.group(2)
            if name not in CONTAINERS:
                issues.append(LmdIssue(lineno, "unknown-directive", f"unknown box ':::{name}'"))
            stack.append((len(opener.group(1)), name, lineno))
            i += 1
            continue
        leaf = _LEAF.match(raw)
        if leaf:
            name = leaf.group(1)
            if name not in LEAVES:
                issues.append(LmdIssue(lineno, "unknown-directive", f"unknown block '::{name}'"))
            elif name == "figure":
                attrs = leaf.group(2) or ""
                media = _MEDIA_ATTR.search(attrs)
                if not media:
                    issues.append(LmdIssue(lineno, "media-missing", "figure needs media=<id>"))
                elif media_exists is not None and not media_exists(int(media.group(1))):
                    issues.append(
                        LmdIssue(lineno, "media-missing", f"media {media.group(1)} not found")
                    )
            i += 1
            continue

        prose.append(raw)
        for name in _TEXT_DIRECTIVE.findall(_strip_math(raw)):
            if name not in TEXT_DIRECTIVES:
                issues.append(
                    LmdIssue(lineno, "unknown-directive", f"unknown inline ':{name}[...]'")
                )
        i += 1

    for _colons, name, line in stack:
        issues.append(LmdIssue(line, "unbalanced-container", f"':::{name}' is never closed"))

    joined = _INLINE_CODE.sub("", "\n".join(prose))
    if joined.count("$$") % 2:
        issues.append(LmdIssue(1, "math-unbalanced", "an odd number of '$$' delimiters"))
    return issues


def extract_media_ids(body: str) -> set[int]:
    """Media pks referenced by ``::figure{media=..}`` lines."""
    ids: set[int] = set()
    for raw in (body or "").splitlines():
        leaf = _LEAF.match(raw)
        if leaf and leaf.group(1) == "figure":
            media = _MEDIA_ATTR.search(leaf.group(2) or "")
            if media:
                ids.add(int(media.group(1)))
    return ids
