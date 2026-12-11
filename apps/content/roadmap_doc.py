"""Roadmap file v1: parse, validate and normalise one roadmap YAML file.

Contract: tahamohammadi-platform ``Docs/03-contracts/ROADMAP-V1.md``.
This module is pure Python + PyYAML and is copied byte-for-byte into
``Back-End/apps/content/roadmap_doc.py``; keep both copies identical.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import yaml

SLUG = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
CHAPTER_REF = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*/[a-z0-9]+(?:-[a-z0-9]+)*$")
KINDS = ("subject", "role")
IMPORTANCE = ("core", "optional", "choice")
LINK_KINDS = ("course", "chapter", "lesson", "roadmap")
RESOURCE_KINDS = ("course", "book", "article", "video", "tool")
LOCALES = ("fa", "en")

LIMITS = {
    "title": 80,
    "summary": 300,
    "audience": 200,
    "stage_title": 60,
    "label": 32,
    "node_summary": 400,
    "resources": 3,
    "stages": 12,
    "nodes": 120,
    "stage_nodes": 14,
    "resource_title": 160,
    "note": 300,
}

Issue = dict  # {"code", "path", "message"}


def _issue(code: str, path: str, message: str) -> Issue:
    return {"code": code, "path": path, "message": message}


def _text(value) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _https(url) -> bool:
    return (
        isinstance(url, str) and re.fullmatch(r"https://[^\s<>\"']+\.[^\s<>\"']+", url) is not None
    )


def parse(text: str, slug: str | None = None) -> tuple[dict | None, list[Issue], list[Issue]]:
    """Return ``(document, errors, warnings)``; ``document`` is None on any error."""
    errors: list[Issue] = []
    warnings: list[Issue] = []
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return None, [_issue("RM_YAML", "", f"not valid YAML: {exc}")], []
    if not isinstance(raw, dict):
        return None, [_issue("RM_YAML", "", "the file must be a mapping")], []

    def err(code: str, path: str, message: str) -> None:
        errors.append(_issue(code, path, message))

    def need_text(obj, key: str, path: str, limit: int | None, required: bool = True) -> str:
        value = _text(obj.get(key)) if isinstance(obj, dict) else None
        if value is None:
            if required:
                err("RM_FIELD", f"{path}.{key}" if path else key, f"{key} is required")
            return ""
        if limit and len(value) > limit:
            err(
                "RM_TOO_LONG",
                f"{path}.{key}" if path else key,
                f"{key} is longer than {limit} characters",
            )
        return value

    if raw.get("roadmap") != 1:
        err("RM_FIELD", "roadmap", "roadmap must be 1")
    doc_slug = _text(raw.get("slug")) or ""
    if not SLUG.fullmatch(doc_slug):
        err("RM_FIELD", "slug", "slug must be lowercase words joined by hyphens")
    elif slug is not None and slug != doc_slug:
        err("RM_FIELD", "slug", f"slug {doc_slug!r} does not match the file name {slug!r}")
    kind = raw.get("kind")
    if kind not in KINDS:
        err("RM_FIELD", "kind", "kind must be subject or role")
    domain = _text(raw.get("domain")) or ""
    if not SLUG.fullmatch(domain):
        err("RM_FIELD", "domain", "domain is required")
    position = raw.get("position", 100)
    if not isinstance(position, int) or isinstance(position, bool):
        err("RM_FIELD", "position", "position must be a whole number")
        position = 100
    locales = raw.get("locales", list(LOCALES))
    if locales not in (["fa", "en"], ["en", "fa"], ["fa"]):
        err("RM_FIELD", "locales", "locales must be [fa, en] or [fa]")
        locales = list(LOCALES)
    locales = [loc for loc in LOCALES if loc in locales]

    def localized(obj, path: str, fields: list[tuple[str, int, bool]]) -> dict:
        out: dict = {}
        for loc in locales:
            block = obj.get(loc) if isinstance(obj, dict) else None
            if not isinstance(block, dict):
                err("RM_LOCALE", f"{path}.{loc}" if path else loc, f"{loc} text is missing")
                continue
            out[loc] = {}
            for key, limit, required in fields:
                value = need_text(block, key, f"{path}.{loc}" if path else loc, limit, required)
                if value:
                    out[loc][key] = value
        return out

    root_text = localized(
        raw,
        "",
        [
            ("title", LIMITS["title"], True),
            ("summary", LIMITS["summary"], True),
            ("audience", LIMITS["audience"], False),
        ],
    )

    reference = []
    for i, ref in enumerate(raw.get("reference") or []):
        path = f"reference[{i}]"
        if not isinstance(ref, dict):
            err("RM_FIELD", path, "a reference is a mapping")
            continue
        title = need_text(ref, "title", path, LIMITS["resource_title"])
        if not _https(ref.get("url")):
            err("RM_URL", f"{path}.url", "url must start with https://")
        item = {"title": title, "url": ref.get("url") or ""}
        note = need_text(ref, "note", path, LIMITS["note"], required=False)
        if note:
            item["note"] = note
        reference.append(item)

    stages_raw = raw.get("stages")
    if not isinstance(stages_raw, list) or not stages_raw:
        err("RM_FIELD", "stages", "at least one stage is required")
        stages_raw = []
    if len(stages_raw) > LIMITS["stages"]:
        err("RM_TOO_LONG", "stages", f"at most {LIMITS['stages']} stages")

    stage_ids: set[str] = set()
    node_stage: dict[str, int] = {}
    stages: list[dict] = []
    total_nodes = 0
    for si, stage in enumerate(stages_raw):
        spath = f"stages[{si}]"
        if not isinstance(stage, dict):
            err("RM_FIELD", spath, "a stage is a mapping")
            continue
        sid = _text(stage.get("id")) or ""
        if not SLUG.fullmatch(sid):
            err("RM_FIELD", f"{spath}.id", "stage id must be a slug")
        elif sid in stage_ids:
            err("RM_DUP_ID", f"{spath}.id", f"stage id {sid!r} repeats")
        stage_ids.add(sid)
        out_stage = {
            "id": sid,
            **localized(stage, spath, [("title", LIMITS["stage_title"], True)]),
            "nodes": [],
        }
        nodes_raw = stage.get("nodes")
        if not isinstance(nodes_raw, list) or not nodes_raw:
            err("RM_FIELD", f"{spath}.nodes", "a stage needs at least one node")
            nodes_raw = []
        if len(nodes_raw) > LIMITS["stage_nodes"]:
            err(
                "RM_TOO_LONG", f"{spath}.nodes", f"at most {LIMITS['stage_nodes']} nodes in a stage"
            )
        for ni, node in enumerate(nodes_raw):
            total_nodes += 1
            npath = f"{spath}.nodes[{ni}]"
            if not isinstance(node, dict):
                err("RM_FIELD", npath, "a node is a mapping")
                continue
            nid = _text(node.get("id")) or ""
            if not SLUG.fullmatch(nid):
                err("RM_FIELD", f"{npath}.id", "node id must be a slug")
            elif nid in node_stage:
                err("RM_DUP_ID", f"{npath}.id", f"node id {nid!r} repeats")
            else:
                node_stage[nid] = si
            importance = node.get("importance", "core")
            if importance not in IMPORTANCE:
                err(
                    "RM_FIELD", f"{npath}.importance", "importance must be core, optional or choice"
                )
                importance = "core"
            choice = _text(node.get("choice"))
            if importance == "choice" and not (choice and SLUG.fullmatch(choice)):
                err("RM_CHOICE", f"{npath}.choice", "a choice node needs a choice group id")
            if importance != "choice":
                choice = None
            requires = node.get("requires") or []
            if not isinstance(requires, list) or not all(isinstance(r, str) for r in requires):
                err("RM_FIELD", f"{npath}.requires", "requires is a list of node ids")
                requires = []
            links = []
            for li, link in enumerate(node.get("links") or []):
                lpath = f"{npath}.links[{li}]"
                keys = list(link.keys()) if isinstance(link, dict) else []
                if len(keys) != 1 or keys[0] not in LINK_KINDS:
                    err(
                        "RM_LINK",
                        lpath,
                        "a link has exactly one of course, chapter, lesson, roadmap",
                    )
                    continue
                lk = keys[0]
                ref = _text(link[lk]) or ""
                pattern = CHAPTER_REF if lk in ("chapter", "lesson") else SLUG
                if not pattern.fullmatch(ref):
                    err("RM_LINK", lpath, f"{lk} reference {ref!r} is not valid")
                    continue
                if lk == "roadmap" and ref == doc_slug:
                    err("RM_ROADMAP_CYCLE", lpath, "a roadmap cannot link to itself")
                    continue
                links.append({"kind": lk, "ref": ref})
            resources = []
            res_raw = node.get("resources") or []
            if len(res_raw) > LIMITS["resources"]:
                err("RM_TOO_LONG", f"{npath}.resources", f"at most {LIMITS['resources']} resources")
            for ri, res in enumerate(res_raw):
                rpath = f"{npath}.resources[{ri}]"
                if not isinstance(res, dict):
                    err("RM_FIELD", rpath, "a resource is a mapping")
                    continue
                if not _https(res.get("url")):
                    err("RM_URL", f"{rpath}.url", "url must start with https://")
                rkind = res.get("kind")
                if rkind not in RESOURCE_KINDS:
                    err(
                        "RM_FIELD",
                        f"{rpath}.kind",
                        "kind must be course, book, article, video or tool",
                    )
                lang = _text(res.get("lang")) or ""
                if not re.fullmatch(r"[a-z]{2}", lang):
                    err("RM_FIELD", f"{rpath}.lang", "lang is a two-letter language code")
                if not isinstance(res.get("free"), bool):
                    err("RM_FIELD", f"{rpath}.free", "free must be true or false")
                title = need_text(res, "title", rpath, LIMITS["resource_title"])
                resources.append(
                    {
                        "url": res.get("url") or "",
                        "kind": rkind,
                        "lang": lang,
                        "free": bool(res.get("free")),
                        "title": title,
                    }
                )
            out_node = {
                "id": nid,
                "importance": importance,
                "choice": choice,
                "requires": list(dict.fromkeys(requires)),
                **localized(
                    node,
                    npath,
                    [("label", LIMITS["label"], True), ("summary", LIMITS["node_summary"], False)],
                ),
                "links": links,
                "resources": resources,
            }
            if not links and not resources:
                warnings.append(
                    _issue("RM_EMPTY_NODE", npath, f"node {nid!r} has no links and no resources")
                )
            out_stage["nodes"].append(out_node)
        stages.append(out_stage)
    if total_nodes > LIMITS["nodes"]:
        err("RM_TOO_LONG", "stages", f"at most {LIMITS['nodes']} nodes in a roadmap")

    # requires: known, not forward, no cycle
    graph: dict[str, list[str]] = {}
    for si, stage in enumerate(stages):
        for ni, node in enumerate(stage["nodes"]):
            npath = f"stages[{si}].nodes[{ni}].requires"
            graph[node["id"]] = []
            for r in node["requires"]:
                if r not in node_stage:
                    err("RM_UNKNOWN_REQUIRES", npath, f"{r!r} is not a node of this roadmap")
                elif node_stage[r] > si:
                    err("RM_FORWARD_REQUIRES", npath, f"{r!r} is in a later stage")
                elif r == node["id"]:
                    err("RM_CYCLE", npath, "a node cannot require itself")
                else:
                    graph[node["id"]].append(r)
    cycle = detect_cycle(graph)
    if cycle:
        err("RM_CYCLE", "stages", "requires form a cycle: " + " -> ".join(cycle))

    # choice groups: >= 2 nodes, all in one stage
    groups: dict[str, set[int]] = {}
    counts: dict[str, int] = {}
    for si, stage in enumerate(stages):
        for node in stage["nodes"]:
            if node["choice"]:
                groups.setdefault(node["choice"], set()).add(si)
                counts[node["choice"]] = counts.get(node["choice"], 0) + 1
    for group, where in groups.items():
        if counts[group] < 2 or len(where) > 1:
            err(
                "RM_CHOICE",
                "stages",
                f"choice group {group!r} needs two or more nodes in one stage",
            )

    if errors:
        return None, errors, warnings
    doc = {
        "roadmap": 1,
        "slug": doc_slug,
        "kind": kind,
        "domain": domain,
        "position": position,
        "locales": locales,
        "reference": reference,
        **root_text,
        "stages": stages,
    }
    return doc, errors, warnings


def detect_cycle(graph: dict[str, list[str]]) -> list[str] | None:
    """Return one cycle as a list of ids (first id repeated at the end), or None."""
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(n: str) -> list[str] | None:
        state[n] = 1
        stack.append(n)
        for m in graph.get(n, []):
            if state.get(m) == 1:
                return stack[stack.index(m) :] + [m]
            if state.get(m) is None:
                found = visit(m)
                if found:
                    return found
        stack.pop()
        state[n] = 2
        return None

    for n in sorted(graph):
        if state.get(n) is None:
            found = visit(n)
            if found:
                return found
    return None


def iter_links(doc: dict):
    """Yield ``(stage_index, node_index, link)`` for every internal link."""
    for si, stage in enumerate(doc["stages"]):
        for ni, node in enumerate(stage["nodes"]):
            for link in node["links"]:
                yield si, ni, link


def check_links(doc: dict, lookup: Callable[[str, str], str]) -> list[Issue]:
    """``lookup(kind, ref)`` returns ``ok``, ``planned`` or ``unknown``.

    Returns RM_LINK_UNKNOWN / RM_LINK_PLANNED issues; the caller decides whether
    they are errors (courses repo) or warnings (backend).
    """
    issues = []
    for si, ni, link in iter_links(doc):
        state = lookup(link["kind"], link["ref"])
        path = f"stages[{si}].nodes[{ni}].links"
        if state == "unknown":
            issues.append(
                _issue("RM_LINK_UNKNOWN", path, f"{link['kind']} {link['ref']!r} does not exist")
            )
        elif state == "planned":
            issues.append(
                _issue(
                    "RM_LINK_PLANNED", path, f"{link['kind']} {link['ref']!r} is a planned course"
                )
            )
    return issues


def roadmap_cycles(docs: dict[str, dict]) -> list[str] | None:
    """A cycle through ``roadmap`` links across several documents, or None."""
    graph = {
        slug: sorted({link["ref"] for _, _, link in iter_links(doc) if link["kind"] == "roadmap"})
        for slug, doc in docs.items()
    }
    return detect_cycle(graph)
