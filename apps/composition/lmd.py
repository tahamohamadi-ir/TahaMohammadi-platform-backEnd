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

from apps.composition.lmd_widgets import check_prose_line, check_widget_config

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
        "predict",
        "reveal",
    }
)
LEAVES = frozenset({"figure"})
TEXT_DIRECTIVES = frozenset({"en", "term", "num", "out"})
FENCES = frozenset({"quiz", "cards", "widget", "conceptmap", "diagram", "derive", "chart"})
WIDGETS = frozenset(
    {
        "plot",
        "formula",
        "matrix2d",
        "vectors",
        "lines",
        "rowops",
        "matmul",
        "cofactor",
        "planes3d",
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
    {
        "mcq",
        "multi",
        "tf",
        "numeric",
        "vector",
        "matrix",
        "order",
        "match",
        "sort",
        "spot",
        "fill",
        "text",
    }
)
_NEEDS_ANSWER = frozenset(
    {"mcq", "multi", "tf", "numeric", "vector", "matrix", "order", "match", "sort", "spot", "fill"}
)
_NEEDS_CHOICES = frozenset({"mcq", "multi"})
# Types the public site cannot render yet. Empty since Learning v2 P3-01
# (order, match, sort, spot and fill are rendered); kept for future types.
UNSUPPORTED_QUIZ_TYPES: frozenset[str] = frozenset()
_SQUARE = re.compile(r"\\square")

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


def _check_quiz(
    data, line: int, ids: dict[str, int], issues: list[LmdIssue], in_predict: bool = False
) -> None:
    if not isinstance(data, dict):
        issues.append(LmdIssue(line, "yaml-error", "quiz must be a mapping"))
        return
    # Inside :::predict the box label is the question, so prompt is optional.
    for key in ("id", "type") if in_predict else ("id", "type", "prompt"):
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
    _check_quiz_shape(qtype, data, line, issues)
    if qtype == "text" and not data.get("model_answer"):
        issues.append(LmdIssue(line, "quiz-missing-field", "text quiz needs 'model_answer'"))
    _register_id(data.get("id"), line, ids, issues)


def _is_list(value, n: int | None = None) -> bool:
    return isinstance(value, list) and (n is None or len(value) == n)


def _check_quiz_shape(qtype, data: dict, line: int, issues: list[LmdIssue]) -> None:
    """Fields of the Learning v2 P3-01 quiz types."""

    def bad(message: str) -> None:
        issues.append(LmdIssue(line, "quiz-bad-shape", message))

    answer = data.get("answer")
    if qtype == "order":
        items = data.get("items")
        if not _is_list(items) or len(items) < 2:
            return bad("order quiz needs an 'items' list")
        if not _is_list(answer, len(items)) or sorted(map(str, answer)) != sorted(
            map(str, range(len(items)))
        ):
            bad("order 'answer' must list every item index once")
    elif qtype == "match":
        left, right = data.get("left"), data.get("right")
        if not _is_list(left) or not _is_list(right) or not left or not right:
            return bad("match quiz needs 'left' and 'right' lists")
        pairs = answer if _is_list(answer) else []
        if len(pairs) != len(left) or any(
            not _is_list(p, 2)
            or not all(isinstance(v, int) for v in p)
            or not (0 <= p[0] < len(left) and 0 <= p[1] < len(right))
            for p in pairs
        ):
            bad("match 'answer' must pair every left index with a right index")
    elif qtype == "sort":
        bins, items = data.get("bins"), data.get("items")
        if not _is_list(bins) or not _is_list(items) or not bins or not items:
            return bad("sort quiz needs 'bins' and 'items' lists")
        if not _is_list(answer, len(items)) or any(
            not isinstance(a, int) or not 0 <= a < len(bins) for a in answer
        ):
            bad("sort 'answer' must give a bin index for every item")
    elif qtype == "spot":
        lines = data.get("lines")
        if not _is_list(lines) or len(lines) < 2:
            return bad("spot quiz needs a 'lines' list")
        if not isinstance(answer, int) or not 0 <= answer < len(lines):
            bad("spot 'answer' must be a line index")
    elif qtype == "fill":
        tex = data.get("tex")
        slots = len(_SQUARE.findall(tex)) if isinstance(tex, str) else 0
        if not slots:
            return bad("fill quiz needs 'tex' with at least one \\square")
        values = answer if _is_list(answer) else [answer]
        flat = [v for row in values for v in (row if isinstance(row, list) else [row])]
        if len(flat) != slots:
            bad(f"fill 'answer' needs {slots} value(s), one per \\square")


def _check_diagram(data, line: int, ids: dict[str, int], issues: list[LmdIssue]) -> None:
    if not isinstance(data, dict) or not _is_list(data.get("items")) or not data["items"]:
        issues.append(LmdIssue(line, "yaml-error", "diagram needs an 'items' list"))
        return
    view = data.get("view")
    if view is not None and (
        not _is_list(view, 4)
        or not all(isinstance(v, (int, float)) for v in view)
        or view[1] <= view[0]
        or view[3] <= view[2]
    ):
        issues.append(LmdIssue(line, "yaml-error", "diagram 'view' is [xmin, xmax, ymin, ymax]"))
    _register_id(data.get("id"), line, ids, issues)


CHART_KINDS = frozenset({"bar", "hbar", "line", "scatter", "histogram"})


def _check_chart(data, line: int, ids: dict[str, int], issues: list[LmdIssue]) -> None:
    """Learning v2 P5-01: ``kind``, ``x`` labels and up to 4 numeric ``series``."""
    series = data.get("series") if isinstance(data, dict) else None
    if not _is_list(series) or not series or len(series) > 4:
        issues.append(LmdIssue(line, "yaml-error", "chart needs 1-4 'series'"))
        return
    for s in series:
        values = s.get("values") if isinstance(s, dict) else None
        if (
            not _is_list(values)
            or not values
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values)
        ):
            issues.append(LmdIssue(line, "yaml-error", "each chart series needs numeric 'values'"))
            return
    kind = data.get("kind", "bar")
    if kind not in CHART_KINDS:
        issues.append(LmdIssue(line, "yaml-error", f"chart 'kind' is one of {sorted(CHART_KINDS)}"))
    x = data.get("x")
    if x is not None and not _is_list(x):
        issues.append(LmdIssue(line, "yaml-error", "chart 'x' is a list of labels"))
    _register_id(data.get("id"), line, ids, issues)


def _check_derive(data, line: int, ids: dict[str, int], issues: list[LmdIssue]) -> None:
    steps = data.get("steps") if isinstance(data, dict) else None
    if (
        not _is_list(steps)
        or not steps
        or any(not isinstance(s, dict) or not isinstance(s.get("tex"), str) for s in steps)
    ):
        issues.append(LmdIssue(line, "yaml-error", "derive needs 'steps' with 'tex'"))
        return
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


def _check_widget(
    name: str,
    data,
    line: int,
    ids: dict[str, int],
    issues: list[LmdIssue],
    known: set[str] | None = None,
) -> None:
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
    for code, message in check_widget_config(name, data, known if known is not None else set()):
        issues.append(LmdIssue(line, code, message))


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
    known: set[str] = set()  # page variables declared so far (:num, params)
    stack: list[tuple[int, str, int]] = []  # (colons, name, line)
    predicts: list[list[int]] = []  # open :::predict boxes: [line, quizzes, reveals]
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
                        _check_quiz(data, lineno, ids, issues, in_predict=bool(predicts))
                        if predicts:
                            predicts[-1][1] += 1
                    elif info == "cards":
                        _check_cards(data, lineno, ids, issues)
                    elif info == "widget":
                        _check_widget(
                            rest.split()[0] if rest else "", data, lineno, ids, issues, known
                        )
                    elif info == "diagram":
                        _check_diagram(data, lineno, ids, issues)
                    elif info == "derive":
                        _check_derive(data, lineno, ids, issues)
                    elif info == "chart":
                        _check_chart(data, lineno, ids, issues)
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
                    _c, closed_name, _l = stack.pop()
                    if closed_name == "predict" and predicts:
                        at, quizzes, reveals = predicts.pop()
                        if quizzes != 1 or reveals != 1:
                            issues.append(
                                LmdIssue(
                                    at,
                                    "predict-shape",
                                    "':::predict' needs exactly one quiz and one ':::reveal'",
                                )
                            )
                    break
            i += 1
            continue
        opener = _CONTAINER_OPEN.match(raw)
        if opener:
            name = opener.group(2)
            if name not in CONTAINERS:
                issues.append(LmdIssue(lineno, "unknown-directive", f"unknown box ':::{name}'"))
            if name == "predict":
                predicts.append([lineno, 0, 0])
            elif name == "reveal" and predicts:
                predicts[-1][2] += 1
            elif name == "reveal":
                issues.append(
                    LmdIssue(lineno, "predict-shape", "':::reveal' belongs inside ':::predict'")
                )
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
        for code, message in check_prose_line(_strip_math(raw), known):
            issues.append(LmdIssue(lineno, code, message))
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
