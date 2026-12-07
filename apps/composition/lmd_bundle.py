"""LMD Bundle v2: bilingual chapter bundles (Learning v2 plan B1-01, B1-02).

Contract: ``Docs/03-contracts/LMD-BUNDLE-V2.md``. This module parses a bundle,
checks fa/en parity, fills the English fences' language-neutral fields from the
Persian ones, and produces the shared check result (contract section E). It
needs no database: the import API passes the chapters and lessons the course
already has, and fills in each record's action itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

from apps.composition.lmd import (
    _CONTAINER_OPEN,
    _FENCE_OPEN,
    validate_lmd,
)

BUNDLE_VERSION = 2
LOCALES = ("fa", "en")
_HEADER = re.compile(r"^@@@ ([A-Za-z]+)\s*$")
_CLOSE = re.compile(r"^@@@\s*$")
_STEP = re.compile(r"^##\s")
DATA_FENCES = ("quiz", "cards", "widget", "conceptmap", "diagram", "derive", "chart", "pylab")

QUIZ_TRANSLATABLE = frozenset(
    {
        "prompt",
        "choices",
        "explain",
        "hint",
        "feedback",
        "model_answer",
        "rubric",
        "labels",
        # Learning v2 P3-01 quiz types
        "items",
        "left",
        "right",
        "bins",
        "lines",
    }
)
WIDGET_TRANSLATABLE = frozenset({"caption", "alt", "labels", "presets", "prompt", "explain"})
# Widget lists where only some keys of each item translate (phase 6).
WIDGET_ITEM_TEXT = {
    "fns": ("label",),
    "regions": ("label", "note"),
    "symbols": ("text",),
    # phase 7: brainmap arrows and questions, signal components
    "arrows": ("label",),
    "questions": ("prompt",),
    "components": ("label",),
    # phase 6 scene: only the text items change language; shapes come from Persian
    "items": ("text",),
}
DIAGRAM_TRANSLATABLE = frozenset({"caption", "alt"})
# Chart labels translate; numbers come from the Persian half.
CHART_TRANSLATABLE = frozenset({"caption", "alt", "x"})
DERIVE_TRANSLATABLE: frozenset[str] = frozenset()
CARD_TRANSLATABLE = frozenset({"q", "a"})
# Python lab: the code and its reference output are the same in both languages.
PYLAB_TRANSLATABLE = frozenset({"title", "caption"})


@dataclass
class BundleIssue:
    code: str
    message: str
    line: int | None = None
    locale: str | None = None
    lesson: str | None = None

    def as_dict(self) -> dict:
        return {
            "code": self.code,
            "locale": self.locale,
            "line": self.line,
            "message": self.message,
        }


@dataclass
class LocalePart:
    meta: dict
    body: str
    line: int  # first body line in the bundle file (1-based)


@dataclass
class BundleChapter:
    meta: dict
    parts: dict[str, LocalePart]
    line: int


@dataclass
class BundleLesson:
    meta: dict
    parts: dict[str, LocalePart]
    line: int


@dataclass
class Bundle:
    meta: dict
    chapters: list[BundleChapter] = field(default_factory=list)
    lessons: list[BundleLesson] = field(default_factory=list)
    # Course glossary terms from `@@@ glossary` blocks: {slug, fa, en, def_fa, def_en}.
    glossary: list[dict] = field(default_factory=list)

    @property
    def locales(self) -> tuple[str, ...]:
        wanted = self.meta.get("locales")
        if isinstance(wanted, list) and wanted:
            return tuple(loc for loc in LOCALES if loc in wanted)
        return LOCALES


# --------------------------------------------------------------------- fences


@dataclass
class Fence:
    lang: str
    meta: str
    start: int  # index of the opening line within the body
    end: int  # index of the closing line (or last line when unclosed)
    text: str


def body_fences(body: str) -> list[Fence]:
    lines = body.split("\n")
    fences: list[Fence] = []
    i = 0
    while i < len(lines):
        m = _FENCE_OPEN.match(lines[i])
        if not m:
            i += 1
            continue
        marker = m.group(2)
        j = i + 1
        while j < len(lines):
            stripped = lines[j].strip()
            if stripped.startswith(marker[0] * len(marker)) and set(stripped) <= {marker[0]}:
                break
            j += 1
        fences.append(
            Fence(m.group(3).lower(), m.group(4).strip(), i, j, "\n".join(lines[i + 1 : j]))
        )
        i = j + 1
    return fences


def _outside_fence_lines(body: str) -> list[tuple[int, str]]:
    lines = body.split("\n")
    inside = set()
    for f in body_fences(body):
        inside.update(range(f.start, f.end + 1))
    return [(i, line) for i, line in enumerate(lines) if i not in inside]


def _load(text: str):
    try:
        return yaml.safe_load(text)
    except yaml.YAMLError:
        return None


def _fence_key(fence: Fence, data) -> tuple:
    if fence.lang == "widget":
        name = fence.meta.split()[0] if fence.meta else ""
        return (f"widget {name}", str(data.get("id")) if isinstance(data, dict) else None)
    if fence.lang == "cards":
        ids = (
            tuple(str(c.get("id")) for c in data if isinstance(c, dict))
            if isinstance(data, list)
            else ()
        )
        return ("cards", ids)
    if fence.lang in ("quiz", "diagram", "derive", "chart", "pylab"):
        return (fence.lang, str(data.get("id")) if isinstance(data, dict) else None)
    return (fence.lang, None)


def data_fences(body: str) -> list[tuple[Fence, object]]:
    return [(f, _load(f.text)) for f in body_fences(body) if f.lang in DATA_FENCES]


def fence_ids(body: str) -> list[str]:
    ids: list[str] = []
    for fence, data in data_fences(body):
        if (
            fence.lang in ("quiz", "widget", "diagram", "derive", "chart", "pylab")
            and isinstance(data, dict)
            and data.get("id")
        ):
            ids.append(str(data["id"]))
        elif fence.lang == "cards" and isinstance(data, list):
            ids.extend(str(c["id"]) for c in data if isinstance(c, dict) and c.get("id"))
    return ids


# --------------------------------------------------------------------- parse


_GLOSSARY_SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _check_glossary(bundle: Bundle, issues: list[BundleIssue]) -> None:
    """Each term needs a slug and a name in every bundle locale; slugs are unique."""
    seen: set[str] = set()
    for term in bundle.glossary:
        line = term.get("__line__", 1)
        slug = str(term.get("slug") or "")
        if not _GLOSSARY_SLUG.match(slug):
            issues.append(
                BundleIssue("MISSING_FIELD", f"glossary term needs a slug (got '{slug}')", line)
            )
            continue
        if slug in seen:
            issues.append(BundleIssue("DUP_SLUG", f"glossary term '{slug}' repeats", line))
        seen.add(slug)
        for loc in bundle.locales:
            if not str(term.get(loc) or "").strip():
                issues.append(
                    BundleIssue(
                        "MISSING_LOCALE", f"glossary term '{slug}' has no '{loc}'", line, loc
                    )
                )


def parse_bundle(text: str) -> tuple[Bundle | None, list[BundleIssue]]:
    """Split a bundle into headers and bodies; report structural problems."""
    issues: list[BundleIssue] = []
    lines = (text or "").replace("\r\n", "\n").split("\n")
    blocks: list[tuple[str, dict, int, list[str], int]] = []  # type, meta, line, body, body_line
    i = 0
    preamble_text = False
    while i < len(lines):
        head = _HEADER.match(lines[i])
        if not head:
            if lines[i].strip() and not blocks:
                preamble_text = True
            i += 1
            continue
        kind, start = head.group(1).lower(), i + 1
        j = i + 1
        while j < len(lines) and not _CLOSE.match(lines[j]) and not _HEADER.match(lines[j]):
            j += 1
        if j >= len(lines) or not _CLOSE.match(lines[j]):
            issues.append(
                BundleIssue("BAD_STRUCTURE", f"'@@@ {kind}' header is never closed", start)
            )
            break
        raw = "\n".join(lines[i + 1 : j])
        try:
            meta = yaml.safe_load(raw) if raw.strip() else {}
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None)
            issues.append(
                BundleIssue(
                    "YAML_ERROR",
                    str(getattr(exc, "problem", exc)),
                    start + 1 + (mark.line if mark is not None else 0),
                )
            )
            meta = None
        if meta is not None and not isinstance(meta, dict):
            issues.append(BundleIssue("YAML_ERROR", f"'{kind}' header must be a mapping", start))
            meta = None
        # Body: until the next header line that is outside a code fence.
        k = j + 1
        fence_marker: str | None = None
        while k < len(lines):
            if fence_marker is None:
                if _HEADER.match(lines[k]):
                    break
                m = _FENCE_OPEN.match(lines[k])
                if m:
                    fence_marker = m.group(2)
            else:
                stripped = lines[k].strip()
                if stripped.startswith(fence_marker[0] * len(fence_marker)) and set(stripped) <= {
                    fence_marker[0]
                }:
                    fence_marker = None
            k += 1
        blocks.append((kind, meta if meta is not None else {}, start, lines[j + 1 : k], j + 2))
        if meta is None:
            blocks[-1] = (kind, {"__invalid__": True}, start, lines[j + 1 : k], j + 2)
        i = k

    if preamble_text:
        issues.append(BundleIssue("BAD_STRUCTURE", "text before the bundle header", 1))
    if not blocks or blocks[0][0] != "bundle":
        issues.append(BundleIssue("BAD_STRUCTURE", "a bundle must start with '@@@ bundle'", 1))
        return None, issues

    bundle_meta = blocks[0][1]
    bundle = Bundle(meta=bundle_meta)
    if "__invalid__" not in bundle_meta:
        if bundle_meta.get("version") != BUNDLE_VERSION:
            issues.append(BundleIssue("MISSING_FIELD", "bundle 'version' must be 2", blocks[0][2]))
        if not bundle_meta.get("course"):
            issues.append(BundleIssue("MISSING_FIELD", "bundle needs 'course'", blocks[0][2]))

    parent: BundleChapter | BundleLesson | None = None
    for kind, meta, line, body, body_line in blocks:
        body_text = "\n".join(body).strip("\n")
        if kind == "bundle":
            if line != blocks[0][2]:
                issues.append(BundleIssue("BAD_STRUCTURE", "a second '@@@ bundle' header", line))
            if body_text.strip():
                issues.append(
                    BundleIssue("BAD_STRUCTURE", "text after the bundle header", body_line)
                )
            continue
        if kind in ("chapter", "lesson"):
            if body_text.strip():
                issues.append(
                    BundleIssue("BAD_STRUCTURE", f"text after a {kind} header", body_line)
                )
            required = ("slug", "position") if kind == "chapter" else ("slug", "chapter")
            if "__invalid__" not in meta:
                for key in required:
                    if meta.get(key) in (None, ""):
                        issues.append(BundleIssue("MISSING_FIELD", f"{kind} needs '{key}'", line))
            parent = (
                BundleChapter(meta, {}, line) if kind == "chapter" else BundleLesson(meta, {}, line)
            )
            (bundle.chapters if kind == "chapter" else bundle.lessons).append(parent)
            continue
        if kind == "glossary":
            parent = None
            if body_text.strip():
                issues.append(
                    BundleIssue("BAD_STRUCTURE", "text after a glossary header", body_line)
                )
            if "__invalid__" not in meta:
                terms = meta.get("terms")
                if not isinstance(terms, list):
                    issues.append(
                        BundleIssue("MISSING_FIELD", "glossary needs a 'terms' list", line)
                    )
                else:
                    for term in terms:
                        bundle.glossary.append(
                            {"__line__": line, **term}
                            if isinstance(term, dict)
                            else {"__line__": line}
                        )
            continue
        if kind in LOCALES:
            if parent is None:
                issues.append(
                    BundleIssue("BAD_STRUCTURE", f"'@@@ {kind}' without a chapter or lesson", line)
                )
                continue
            if kind in parent.parts:
                issues.append(
                    BundleIssue("BAD_STRUCTURE", f"a second '@@@ {kind}' for the same item", line)
                )
                continue
            if "__invalid__" not in meta and not meta.get("title"):
                issues.append(BundleIssue("MISSING_FIELD", f"'{kind}' needs 'title'", line, kind))
            if isinstance(parent, BundleChapter) and body_text.strip():
                issues.append(
                    BundleIssue("BAD_STRUCTURE", "chapters have no body", body_line, kind)
                )
            parent.parts[kind] = LocalePart(meta, "\n".join(body).rstrip("\n") + "\n", body_line)
            continue
        issues.append(BundleIssue("BAD_STRUCTURE", f"unknown header type '{kind}'", line))

    _check_glossary(bundle, issues)
    seen: dict[str, int] = {}
    for item in [*bundle.chapters, *bundle.lessons]:
        kind = "chapter" if isinstance(item, BundleChapter) else "lesson"
        slug = str(item.meta.get("slug") or "")
        if slug:
            key = f"{kind}:{slug}"
            if key in seen:
                issues.append(BundleIssue("DUP_SLUG", f"{kind} '{slug}' repeats", item.line))
            seen[key] = item.line
        for locale in bundle.locales:
            if locale not in item.parts:
                issues.append(
                    BundleIssue(
                        "MISSING_LOCALE", f"{kind} '{slug}' has no '{locale}'", item.line, locale
                    )
                )
    return bundle, issues


# --------------------------------------------------------------------- parity


def _steps(body: str) -> int:
    return sum(1 for _, line in _outside_fence_lines(body) if _STEP.match(line))


def _containers(body: str) -> list[str]:
    names = []
    for _, line in _outside_fence_lines(body):
        m = _CONTAINER_OPEN.match(line)
        if m:
            names.append(m.group(2))
    return names


def fence_sequence(body: str) -> list[tuple]:
    return [_fence_key(f, d) for f, d in data_fences(body)]


def check_parity(fa_body: str, en_body: str) -> list[BundleIssue]:
    issues = []
    if _steps(fa_body) != _steps(en_body):
        issues.append(
            BundleIssue(
                "STEP_COUNT",
                f"fa has {_steps(fa_body)} steps, en has {_steps(en_body)}",
                locale="en",
            )
        )
    if _containers(fa_body) != _containers(en_body):
        issues.append(
            BundleIssue(
                "CONTAINER_SEQ",
                f"boxes differ: fa {_containers(fa_body)} vs en {_containers(en_body)}",
                locale="en",
            )
        )
    if fence_sequence(fa_body) != fence_sequence(en_body):
        issues.append(
            BundleIssue(
                "FENCE_SEQ", "quizzes, cards or widgets differ between fa and en", locale="en"
            )
        )
    return issues


# --------------------------------------------------------------------- merge


def _dump(data) -> str:
    return yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False, default_flow_style=None, width=4096
    ).rstrip("\n")


class _BlockDumper(yaml.SafeDumper):
    pass


_BlockDumper.add_representer(
    str,
    lambda dumper, value: dumper.represent_scalar(
        "tag:yaml.org,2002:str", value, style="|" if "\n" in value else None
    ),
)


def _dump_block(data) -> str:
    """Keep multi-line strings as `|` blocks (Python code). Other fences keep
    `_dump`, so lessons already published are not rewritten on the next sync."""
    return yaml.dump(
        data,
        Dumper=_BlockDumper,
        allow_unicode=True,
        sort_keys=False,
        default_flow_style=False,
        width=4096,
    ).rstrip("\n")


def _merge_mapping(fa: dict, en: dict, translatable: frozenset, what: str, issues: list, line: int):
    merged: dict = {}
    order = [k for k in ("id", "type") if k in fa] + [k for k in fa if k not in ("id", "type")]
    for key in order:
        if key in translatable and key in en:
            merged[key] = en[key]
        else:
            if key in en and key not in translatable and en[key] != fa[key]:
                issues.append(
                    BundleIssue(
                        "NEUTRAL_MISMATCH", f"{what}: '{key}' must match Persian", line, "en"
                    )
                )
            merged[key] = fa[key]
    for key, value in en.items():
        if key in merged:
            continue
        if key in translatable:
            merged[key] = value
        else:
            issues.append(
                BundleIssue(
                    "NEUTRAL_MISMATCH", f"{what}: '{key}' is not in the Persian fence", line, "en"
                )
            )
    return merged


def _merge_items(fa_items: list, en_items, subkeys: tuple[str, ...], key: str = "f") -> list:
    """Persian list items with only ``subkeys`` taken from the English twin."""
    en_items = en_items if isinstance(en_items, list) else []
    out = []
    for idx, item in enumerate(fa_items):
        en_item = en_items[idx] if idx < len(en_items) else None
        if isinstance(en_item, dict) and any(k in en_item for k in subkeys):
            # A bare list item is a plot function or a brainmap region id.
            item = dict(item) if isinstance(item, dict) else {key: item}
            for k in subkeys:
                if k in en_item:
                    item[k] = en_item[k]
        out.append(item)
    return out


def merge_neutral(fa_body: str, en_body: str, en_line: int = 1) -> tuple[str, list[BundleIssue]]:
    """Fill each English data fence's neutral fields from its Persian twin."""
    issues: list[BundleIssue] = []
    fa_by_key: dict[tuple, object] = {}
    fa_cards: dict[str, dict] = {}
    fa_maps: list = []
    for fence, data in data_fences(fa_body):
        if fence.lang == "cards" and isinstance(data, list):
            fa_cards.update({str(c.get("id")): c for c in data if isinstance(c, dict)})
        elif fence.lang == "conceptmap":
            fa_maps.append(data)
        elif isinstance(data, dict) and data.get("id"):
            fa_by_key[_fence_key(fence, data)] = data

    lines = en_body.split("\n")
    replacements: list[tuple[int, int, str]] = []
    map_index = 0
    for fence, data in data_fences(en_body):
        line = en_line + fence.start
        merged = None
        if fence.lang == "cards" and isinstance(data, list):
            merged = []
            for card in data:
                if not isinstance(card, dict):
                    continue
                twin = fa_cards.get(str(card.get("id")))
                merged.append(
                    _merge_mapping(
                        twin, card, CARD_TRANSLATABLE, f"card {card.get('id')}", issues, line
                    )
                    if twin
                    else card
                )
        elif fence.lang == "conceptmap":
            twin = fa_maps[map_index] if map_index < len(fa_maps) else None
            map_index += 1
            if isinstance(twin, dict) and isinstance(data, dict):
                merged = dict(twin)
                en_nodes = data.get("nodes") or []
                nodes = []
                for idx, node in enumerate(twin.get("nodes") or []):
                    node = dict(node) if isinstance(node, dict) else node
                    if (
                        isinstance(node, dict)
                        and idx < len(en_nodes)
                        and isinstance(en_nodes[idx], dict)
                    ):
                        if "label" in en_nodes[idx]:
                            node["label"] = en_nodes[idx]["label"]
                    nodes.append(node)
                merged["nodes"] = nodes
        elif isinstance(data, dict):
            twin = fa_by_key.get(_fence_key(fence, data))
            if isinstance(twin, dict):
                translatable = {
                    "quiz": QUIZ_TRANSLATABLE,
                    "diagram": DIAGRAM_TRANSLATABLE,
                    "derive": DERIVE_TRANSLATABLE,
                    "chart": CHART_TRANSLATABLE,
                    "pylab": PYLAB_TRANSLATABLE,
                }.get(fence.lang, WIDGET_TRANSLATABLE)
                if fence.lang == "chart":
                    translatable = translatable | {"series"}
                if fence.lang == "diagram":
                    translatable = translatable | {"items"}
                if fence.lang == "widget":
                    translatable = translatable | {
                        k for k in WIDGET_ITEM_TEXT if isinstance(twin.get(k), list)
                    }
                merged = _merge_mapping(
                    twin,
                    data,
                    translatable | {"steps"},
                    f"{fence.lang} {data.get('id')}",
                    issues,
                    line,
                )
                if fence.lang == "widget":
                    for key, subkeys in WIDGET_ITEM_TEXT.items():
                        if isinstance(twin.get(key), list):
                            merged[key] = _merge_items(
                                twin[key], data.get(key), subkeys, "id" if key == "regions" else "f"
                            )
                if fence.lang == "diagram" and isinstance(twin.get("items"), list):
                    # Only item labels are translatable; geometry comes from Persian.
                    en_items = data.get("items") if isinstance(data.get("items"), list) else []
                    items = []
                    for idx, item in enumerate(twin["items"]):
                        item = dict(item) if isinstance(item, dict) else item
                        if (
                            isinstance(item, dict)
                            and idx < len(en_items)
                            and isinstance(en_items[idx], dict)
                        ):
                            for key in ("label", "text"):
                                if key in en_items[idx]:
                                    item[key] = en_items[idx][key]
                        items.append(item)
                    merged["items"] = items
                if fence.lang == "chart" and isinstance(twin.get("series"), list):
                    # Series names translate; values must match the Persian ones.
                    en_series = data.get("series") if isinstance(data.get("series"), list) else []
                    series = []
                    for idx, item in enumerate(twin["series"]):
                        item = dict(item) if isinstance(item, dict) else item
                        en_item = en_series[idx] if idx < len(en_series) else None
                        if isinstance(item, dict) and isinstance(en_item, dict):
                            if "values" in en_item and en_item["values"] != item.get("values"):
                                issues.append(
                                    BundleIssue(
                                        "NEUTRAL_MISMATCH",
                                        f"chart {data.get('id')}: series values must match Persian",
                                        line,
                                        "en",
                                    )
                                )
                            if "name" in en_item:
                                item["name"] = en_item["name"]
                        series.append(item)
                    merged["series"] = series
                if "steps" in twin:
                    fa_steps = twin["steps"] if isinstance(twin["steps"], list) else []
                    en_steps = data.get("steps") if isinstance(data.get("steps"), list) else []
                    steps = []
                    for idx, step in enumerate(fa_steps):
                        step = dict(step) if isinstance(step, dict) else step
                        if (
                            isinstance(step, dict)
                            and idx < len(en_steps)
                            and isinstance(en_steps[idx], dict)
                            and "note" in en_steps[idx]
                        ):
                            step["note"] = en_steps[idx]["note"]
                        steps.append(step)
                    merged["steps"] = steps
        if merged is not None and merged != data:
            dump = _dump_block if fence.lang == "pylab" else _dump
            replacements.append((fence.start + 1, fence.end, dump(merged)))
    for start, end, text in sorted(replacements, reverse=True):
        lines[start:end] = text.split("\n")
    return "\n".join(lines), issues


# --------------------------------------------------------------------- check


@dataclass
class LessonResult:
    slug: str
    chapter: str
    meta: dict
    bodies: dict[str, str]  # merged, ready to store
    titles: dict[str, dict]
    errors: list[BundleIssue] = field(default_factory=list)
    warnings: list[BundleIssue] = field(default_factory=list)


@dataclass
class BundleCheck:
    bundle: Bundle | None
    errors: list[BundleIssue]
    lessons: list[LessonResult]

    @property
    def ok(self) -> bool:
        return not self.errors and all(not lesson.errors for lesson in self.lessons)

    def report(self, actions: dict | None = None, ids: dict | None = None) -> dict:
        """Contract section E. ``actions``/``ids`` come from the import API."""
        actions = actions or {}
        ids = ids or {}
        chapters = []
        if self.bundle:
            for ch in self.bundle.chapters:
                slug = str(ch.meta.get("slug") or "")
                chapters.append(
                    {
                        "slug": slug,
                        "action": actions.get(("chapter", slug), "create"),
                        "locales": [loc for loc in LOCALES if loc in ch.parts],
                    }
                )
        return {
            "ok": self.ok,
            "chapters": chapters,
            "glossary": [str(t.get("slug")) for t in (self.bundle.glossary if self.bundle else [])],
            "lessons": [
                {
                    "slug": lesson.slug,
                    "chapter": lesson.chapter,
                    "action": actions.get(("lesson", lesson.slug), "create"),
                    "locales": {
                        loc: ids.get((lesson.slug, loc), {"id": None, "status": None})
                        for loc in LOCALES
                    },
                    "errors": [e.as_dict() for e in lesson.errors],
                    "warnings": [w.as_dict() for w in lesson.warnings],
                }
                for lesson in self.lessons
            ],
            "errors": [e.as_dict() for e in self.errors],
        }


def check_bundle(
    text: str,
    known_chapters: set[str] | None = None,
    known_lessons: set[str] | None = None,
    lint: bool = True,
) -> BundleCheck:
    """Parse, check parity, merge English fences, validate and lint a bundle."""
    from apps.composition.lmd_lint import lint_lesson

    known_chapters = known_chapters or set()
    known_lessons = known_lessons or set()
    bundle, structural = parse_bundle(text)
    if bundle is None:
        return BundleCheck(None, structural, [])

    bundle_errors = [
        i for i in structural if i.code in ("BAD_STRUCTURE", "YAML_ERROR") or not i.lesson
    ]
    chapter_slugs = {str(c.meta.get("slug")) for c in bundle.chapters} | known_chapters
    lesson_slugs = {str(lesson.meta.get("slug")) for lesson in bundle.lessons} | known_lessons
    seen_ids: dict[str, dict[str, int]] = {loc: {} for loc in LOCALES}
    results: list[LessonResult] = []
    for lesson in bundle.lessons:
        slug = str(lesson.meta.get("slug") or "")
        result = LessonResult(
            slug=slug,
            chapter=str(lesson.meta.get("chapter") or ""),
            meta=lesson.meta,
            bodies={},
            titles={loc: part.meta for loc, part in lesson.parts.items()},
        )
        # Move per-lesson structural issues from the bundle list to the lesson.
        for issue in list(bundle_errors):
            if issue.code == "MISSING_LOCALE" and issue.line == lesson.line:
                bundle_errors.remove(issue)
                result.errors.append(issue)
        if result.chapter and result.chapter not in chapter_slugs:
            result.errors.append(
                BundleIssue(
                    "UNKNOWN_CHAPTER",
                    f"chapter '{result.chapter}' is not in the bundle or course",
                    lesson.line,
                )
            )
        requires = lesson.meta.get("requires") or []
        for req in requires if isinstance(requires, list) else [requires]:
            if str(req) not in lesson_slugs:
                result.errors.append(
                    BundleIssue(
                        "UNKNOWN_REQUIRES",
                        f"required lesson '{req}' is not in the bundle or course",
                        lesson.line,
                    )
                )
        fa = lesson.parts.get("fa")
        en = lesson.parts.get("en")
        if fa:
            result.bodies["fa"] = fa.body
        if fa and en:
            for issue in check_parity(fa.body, en.body):
                issue.line = en.line
                result.errors.append(issue)
            merged, merge_issues = merge_neutral(fa.body, en.body, en.line)
            result.errors.extend(merge_issues)
            result.bodies["en"] = merged
        elif en:
            result.bodies["en"] = en.body
        fence_mismatch = any(e.code == "FENCE_SEQ" for e in result.errors)
        for loc, body in result.bodies.items():
            part = lesson.parts[loc]
            if loc == "en" and fence_mismatch:
                continue  # unmatched English fences cannot be filled; FENCE_SEQ says why
            for issue in validate_lmd(body):
                result.errors.append(
                    BundleIssue(
                        "LMD_INVALID",
                        f"{issue.code}: {issue.message}",
                        part.line + issue.line - 1,
                        loc,
                    )
                )
            for fid in fence_ids(body):
                if fid in seen_ids[loc] and seen_ids[loc][fid] != lesson.line:
                    result.errors.append(
                        BundleIssue("DUP_ID", f"id '{fid}' repeats in the bundle", part.line, loc)
                    )
                seen_ids[loc].setdefault(fid, lesson.line)
        if lint and fa and str(lesson.meta.get("kind") or "lesson") == "lesson":
            for issue in lint_lesson(fa.body):
                result.warnings.append(
                    BundleIssue(
                        issue.code,
                        issue.message,
                        fa.line + issue.line - 1 if issue.line else None,
                        "fa",
                    )
                )
        results.append(result)
    return BundleCheck(bundle, bundle_errors, results)
