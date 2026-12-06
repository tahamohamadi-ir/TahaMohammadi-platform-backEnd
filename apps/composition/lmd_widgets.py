"""LMD checks for page variables and the phase 6 widgets (Learning v2 P3-03, P6).

Mirrors the public site's compiler so a lesson that would lose a widget at
build time is rejected at import instead:

* ``:num[2]{#k min=1 max=5 step=1}`` declares page variable ``k``;
  ``:out{e="k*k"}`` shows a value computed from declared variables.
* ``plot`` and ``formula`` ``params`` declare variables; their expressions and
  ``\\var{name}`` may only use variables declared earlier in the lesson.
* ``planes3d`` coefficients, ``matmul`` shapes, ``cofactor`` squareness and
  ``hotspot`` regions are checked the same way the site checks them;
  ``brainmap``, ``signal`` and ``lif`` (phase 7) live in ``lmd_neuro``.

Expressions use numbers, names, ``+ - * / ^``, parentheses and a fixed set of
functions. Parsing is a small recursive descent; nothing is evaluated.
"""

from __future__ import annotations

import re
from fractions import Fraction

from apps.composition.lmd_neuro import check_brainmap, check_erp, check_lif, check_signal

FUNCS = {
    "abs": (1, 1),
    "sqrt": (1, 1),
    "round": (1, 1),
    "floor": (1, 1),
    "ceil": (1, 1),
    "sin": (1, 1),
    "cos": (1, 1),
    "tan": (1, 1),
    "exp": (1, 1),
    "log": (1, 1),
    "min": (1, 8),
    "max": (1, 8),
}
CONSTS = frozenset({"pi", "e"})
RESERVED = frozenset({"pi", "e", "x"})

_TOKEN = re.compile(r"\s*(?:(\d+\.?\d*|\.\d+)|([A-Za-z_]\w*)|([-+*/^(),]))")
_NAME = re.compile(r"^[A-Za-z_]\w*$")
_NUM = re.compile(r"(?<![:\w\\]):num\[([^\]]*)\](\{[^}]*\})?")
_OUT = re.compile(r"(?<![:\w\\]):out(?:\[[^\]]*\])?(\{[^}]*\})?")
_ATTR = re.compile(r"#([A-Za-z_]\w*)|([A-Za-z_]\w*)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s}]+)")
_VAR = re.compile(r"\\var\{([^}]*)\}")


class ExprError(ValueError):
    pass


def expr_names(src) -> set[str]:
    """Variable names an expression reads; raises ExprError on bad syntax."""
    if isinstance(src, bool) or not isinstance(src, (str, int, float)):
        raise ExprError("expression must be text or a number")
    text = str(src)
    if not text.strip():
        raise ExprError("empty")
    if len(text) > 400:
        raise ExprError("too long")
    tokens: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        if text[pos:].strip() == "":
            break
        m = _TOKEN.match(text, pos)
        if not m:
            raise ExprError(f"unexpected '{text[pos:].strip()[0]}'")
        kind = "num" if m.group(1) else "name" if m.group(2) else "op"
        tokens.append((kind, m.group(1) or m.group(2) or m.group(3)))
        pos = m.end()
    names: set[str] = set()
    p = 0

    def peek(value: str) -> bool:
        return p < len(tokens) and tokens[p] == ("op", value)

    def expect(value: str) -> None:
        nonlocal p
        if not peek(value):
            raise ExprError(f"expected '{value}'")
        p += 1

    def total() -> None:
        nonlocal p
        product()
        while peek("+") or peek("-"):
            p += 1
            product()

    def product() -> None:
        nonlocal p
        unary()
        while peek("*") or peek("/"):
            p += 1
            unary()

    def unary() -> None:
        nonlocal p
        if peek("-") or peek("+"):
            p += 1
            unary()
            return
        atom()
        if peek("^"):
            p += 1
            unary()

    def atom() -> None:
        nonlocal p
        if p >= len(tokens):
            raise ExprError("unexpected end")
        kind, value = tokens[p]
        p += 1
        if kind == "num":
            return
        if kind == "name":
            if peek("("):
                if value not in FUNCS:
                    raise ExprError(f"unknown function '{value}'")
                p += 1
                count = 1
                total()
                while peek(","):
                    p += 1
                    total()
                    count += 1
                expect(")")
                low, high = FUNCS[value]
                if not low <= count <= high:
                    raise ExprError(f"wrong number of arguments to '{value}'")
                return
            if value not in CONSTS:
                names.add(value)
            return
        if value == "(":
            total()
            expect(")")
            return
        raise ExprError(f"unexpected '{value}'")

    total()
    if p < len(tokens):
        raise ExprError(f"unexpected '{tokens[p][1]}'")
    return names


def _attrs(raw: str | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in _ATTR.finditer((raw or "").strip("{}")):
        if m.group(1):
            out["id"] = m.group(1)
        else:
            out[m.group(2)] = m.group(3).strip("\"'")
    return out


def _number(v) -> float | None:
    if isinstance(v, bool):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _param(v) -> tuple[float, float, float, float] | None:
    if not isinstance(v, list) or len(v) < 3:
        return None
    nums = [_number(x) for x in v[:4]]
    if any(n is None for n in nums):
        return None
    lo, hi, step = nums[0], nums[1], nums[2]
    default = nums[3] if len(nums) > 3 else lo
    if lo >= hi or step <= 0 or not lo <= default <= hi:
        return None
    return lo, hi, step, default


def declare(name: str, known: set[str], problems: list[tuple[str, str]]) -> None:
    if not _NAME.match(name or "") or name in RESERVED:
        problems.append(("tangle-name", f"bad variable name '{name}'"))
    else:
        known.add(name)


def check_prose_line(line: str, known: set[str]) -> list[tuple[str, str]]:
    """`:num` and `:out` in one prose line, in reading order."""
    problems: list[tuple[str, str]] = []
    events = [(m.start(), "num", m) for m in _NUM.finditer(line)] + [
        (m.start(), "out", m) for m in _OUT.finditer(line)
    ]
    for _at, kind, m in sorted(events, key=lambda e: e[0]):
        if kind == "num":
            a = _attrs(m.group(2))
            value = _number(m.group(1).strip())
            lo, hi = _number(a.get("min")), _number(a.get("max"))
            step = _number(a.get("step", 1))
            if (
                not a.get("id")
                or None in (value, lo, hi, step)
                or lo >= hi
                or step <= 0
                or not lo <= value <= hi
            ):
                problems.append(
                    (
                        "tangle-config",
                        ":num needs a number label, #name, min < max, step > 0 "
                        "and min <= value <= max",
                    )
                )
                continue
            declare(a["id"], known, problems)
        else:
            a = _attrs(m.group(1))
            try:
                missing = sorted(expr_names(a.get("e", "")) - known)
            except ExprError as exc:
                problems.append(("tangle-expr", f":out expression: {exc}"))
                continue
            if missing:
                problems.append(
                    ("tangle-undefined", f":out uses {', '.join(missing)} before it is defined")
                )
    return problems


def _uses(src, allowed: set[str], what: str, problems: list[tuple[str, str]]) -> None:
    try:
        for name in sorted(expr_names(src) - allowed):
            problems.append(("widget-config", f"{what} uses unknown variable '{name}'"))
    except ExprError as exc:
        problems.append(("widget-config", f"{what}: {exc}"))


def _params(data: dict, problems: list[tuple[str, str]]) -> list[str]:
    raw = data.get("params") or {}
    if not isinstance(raw, dict):
        problems.append(("widget-config", "params must be a mapping"))
        return []
    names = []
    for key, value in raw.items():
        if _param(value) is None:
            problems.append(("widget-config", f"param '{key}' must be [min, max, step, default]"))
        else:
            names.append(str(key))
    return names


def _matrix(v, what: str, problems: list[tuple[str, str]]) -> list[list[Fraction]] | None:
    if not isinstance(v, list) or not v or not all(isinstance(r, list) for r in v):
        problems.append(("widget-config", f"{what} must be a list of rows"))
        return None
    try:
        rows = [[Fraction(str(x).replace("−", "-")) for x in r] for r in v]
    except (ValueError, ZeroDivisionError):
        problems.append(("widget-config", f"{what} entries must be numbers or fractions"))
        return None
    width = len(rows[0])
    if len(rows) > 4 or not 0 < width <= 5 or any(len(r) != width for r in rows):
        problems.append(("widget-config", f"{what} must be rectangular, at most 4 rows"))
        return None
    return rows


_SCENE_KINDS = ("rect", "circle", "ellipse", "line", "poly", "curve", "text", "g")
_SCENE_COLOURS = {
    "1",
    "2",
    "3",
    "4",
    "5",
    "6",
    "ink",
    "muted",
    "soft",
    "line",
    "white",
    "skin",
    "none",
}
_SCENE_PLACEHOLDER = re.compile(r"\{([^}|]+)(?:\|\d)?\}")


def _scene_exprs(items, visit, path="items", depth=0):
    for i, it in enumerate(items):
        o = it if isinstance(it, dict) else {}
        at = f"{path}[{i}]"
        kind = next((k for k in _SCENE_KINDS if k in o), None)
        if kind is None:
            continue

        def num(v, what, extra=(), at=at):
            if v is not None and not isinstance(v, bool):
                visit(str(v), f"{at}.{what}", extra)

        for k in ("o", "scale", "rot", "w", "hue", "sat", "lum"):
            if k in o:
                num(o[k], k)
        if isinstance(o.get("at"), list):
            for j, v in enumerate(o["at"]):
                num(v, f"at[{j}]")
        v = o[kind]
        if kind == "g":
            if depth < 3 and isinstance(v, list):
                _scene_exprs(v, visit, f"{at}.g", depth + 1)
        elif kind == "poly":
            for j, pt in enumerate(v if isinstance(v, list) else []):
                if isinstance(pt, list):
                    for k, c in enumerate(pt):
                        num(c, f"poly[{j}][{k}]")
        elif kind == "curve":
            c = v if isinstance(v, dict) else {}
            num(c.get("x"), "curve.x", ("u",))
            num(c.get("y"), "curve.y", ("u",))
            for j, x in enumerate(c.get("u") if isinstance(c.get("u"), list) else []):
                num(x, f"curve.u[{j}]")
        elif kind == "text":
            a = v if isinstance(v, list) else []
            num(a[0] if a else None, "text[0]")
            num(a[1] if len(a) > 1 else None, "text[1]")
            for m in _SCENE_PLACEHOLDER.finditer(str(a[2]) if len(a) > 2 else ""):
                visit(m.group(1), f"{at}.text", ())
        elif isinstance(v, list):
            for j, x in enumerate(v):
                num(x, f"{kind}[{j}]")


def _scene_count(items, problems, depth=0) -> int:
    n = 0
    for it in items:
        n += 1
        o = it if isinstance(it, dict) else {}
        if not any(k in o for k in _SCENE_KINDS):
            problems.append(
                ("widget-config", "a scene item needs one of: " + ", ".join(_SCENE_KINDS))
            )
        for k in ("c", "fill", "stroke"):
            if k in o and str(o[k]) not in _SCENE_COLOURS:
                problems.append(("widget-config", f"scene colour '{o[k]}' is not allowed"))
        if isinstance(o.get("g"), list):
            if depth >= 3:
                problems.append(("widget-config", "scene groups nest at most three deep"))
            else:
                n += _scene_count(o["g"], problems, depth + 1)
    return n


def _scene(data: dict, known: set[str], problems: list[tuple[str, str]]) -> None:
    params = _params(data, problems)
    names = known | set(params) | {"t"}
    calc = data.get("calc") or {}
    if not isinstance(calc, dict):
        problems.append(("widget-config", "calc must be a mapping"))
        calc = {}
    for k, src in calc.items():
        _uses(src, names, f"calc '{k}'", problems)
        if k in names:
            problems.append(("widget-config", f"calc '{k}' repeats a name"))
        names.add(str(k))
    items = data.get("items")
    if not isinstance(items, list) or not items:
        problems.append(("widget-config", "scene needs items"))
        items = []
    if _scene_count(items, problems) > 160:
        problems.append(("widget-config", "a scene has at most 160 items"))

    def visit(src, what, extra):
        _uses(src, names | set(extra), what, problems)

    _scene_exprs(items, visit)
    time = data.get("time")
    if isinstance(time, dict):
        try:
            period = float(time.get("period", 6))
            still = float(time.get("still", 0.35))
        except (TypeError, ValueError):
            period, still = 0.0, -1.0
        if not 1 <= period <= 30:
            problems.append(("widget-config", "time.period is 1 to 30 s"))
        if not 0 <= still <= 1:
            problems.append(("widget-config", "time.still is 0 to 1"))
    try:
        w, h = float(data.get("w", 400)), float(data.get("h", 240))
    except (TypeError, ValueError):
        w, h = 0.0, 0.0
    if not (100 <= w <= 1000 and 80 <= h <= 800):
        problems.append(("widget-config", "w is 100 to 1000 and h is 80 to 800"))
    for p in params:
        declare(p, known, problems)


def check_widget_config(name: str, data: dict, known: set[str]) -> list[tuple[str, str]]:
    """Phase 6 widget configs; declares their params in ``known``."""
    problems: list[tuple[str, str]] = []
    if name == "plot":
        params = _params(data, problems)
        allowed = known | set(params)
        fns = data.get("fns")
        if not isinstance(fns, list) or not fns:
            problems.append(("widget-config", "plot needs fns"))
            fns = []
        for i, f in enumerate(fns[:4]):
            src = f.get("f") if isinstance(f, dict) else f
            _uses(src, allowed | {"x"}, f"fns[{i}]", problems)
        for i, pt in enumerate(data.get("points") or []):
            xy = pt[:2] if isinstance(pt, list) else [(pt or {}).get("x"), (pt or {}).get("y")]
            for k, src in zip("xy", xy, strict=False):
                _uses(src, allowed, f"points[{i}].{k}", problems)
        trace = data.get("trace")
        if isinstance(trace, dict) and str(trace.get("var", "")) not in params:
            problems.append(("widget-config", "trace.var must be one of the params"))
        for p in params:
            declare(p, known, problems)
    elif name == "scene":
        _scene(data, known, problems)
    elif name == "formula":
        if not isinstance(data.get("tex"), str):
            problems.append(("widget-config", "formula needs id and tex"))
            return problems
        for p in _params(data, problems):
            declare(p, known, problems)
        for var in _VAR.findall(data["tex"]):
            if var not in known:
                problems.append(("tangle-undefined", f"formula uses '{var}' before it is defined"))
    elif name == "planes3d":
        planes = data.get("planes")
        if not isinstance(planes, list) or not 1 <= len(planes) <= 3:
            problems.append(("widget-config", "planes3d needs 1 to 3 planes [a, b, c, d]"))
            return problems
        for i, plane in enumerate(planes):
            if not isinstance(plane, list) or len(plane) != 4:
                problems.append(("widget-config", f"planes[{i}] must be [a, b, c, d]"))
                continue
            for k, src in enumerate(plane):
                _uses(src, known, f"planes[{i}][{k}]", problems)
    elif name == "matmul":
        a = _matrix(data.get("a"), "a", problems)
        b = _matrix(data.get("b"), "b", problems)
        if a and b and len(a[0]) != len(b):
            problems.append(
                (
                    "widget-config",
                    f"columns of a ({len(a[0])}) must equal rows of b ({len(b)})",
                )
            )
    elif name == "cofactor":
        m = _matrix(data.get("matrix"), "matrix", problems)
        if m and (len(m) < 2 or any(len(r) != len(m) for r in m)):
            problems.append(("widget-config", "cofactor needs a square matrix, 2×2 to 4×4"))
        along = data.get("along")
        if m and along not in (None, "best"):
            ok = re.fullmatch(r"[rcRC](\d)", str(along))
            if not ok or not 1 <= int(ok.group(1)) <= len(m):
                problems.append(("widget-config", "along must be 'best', r1..r4 or c1..c4"))
    elif name == "hotspot":
        if data.get("media") is None and not isinstance(data.get("diagram"), dict):
            problems.append(("widget-config", "hotspot needs media or diagram"))
        ids = []
        for r in data.get("regions") or []:
            r = r if isinstance(r, dict) else {}
            pts = []
            if isinstance(r.get("rect"), list) and len(r["rect"]) == 4:
                x, y, w, h = (_number(v) for v in r["rect"])
                if None not in (x, y, w, h):
                    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h)]
            elif isinstance(r.get("poly"), list):
                pts = [tuple(_number(v) for v in p) for p in r["poly"] if isinstance(p, list)]
            if (
                not r.get("id")
                or len(pts) < 3
                or any(len(p) != 2 or None in p or not all(0 <= v <= 100 for v in p) for p in pts)
            ):
                problems.append(
                    (
                        "widget-config",
                        "each region needs id and rect [x,y,w,h] or poly, in percent 0..100",
                    )
                )
                return problems
            ids.append(str(r["id"]))
        answer = data.get("answer")
        answers = [str(a) for a in (answer if isinstance(answer, list) else [answer])]
        if not ids or not all(a in ids for a in answers):
            problems.append(
                ("widget-config", "hotspot needs regions and an answer that names one of them")
            )
    elif name == "brainmap":
        check_brainmap(data, problems)
    elif name == "signal":
        check_signal(data, problems)
    elif name == "lif":
        check_lif(data, problems)
    elif name == "erp":
        check_erp(data, problems)
    return problems
