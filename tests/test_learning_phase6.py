"""Learning v2 P3-03 and phase 6: page variables and the new widget configs."""

import pytest
import yaml

from apps.composition.lmd import validate_lmd
from apps.composition.lmd_bundle import merge_neutral
from apps.composition.lmd_widgets import ExprError, expr_names


def codes(body: str) -> list[str]:
    return [i.code for i in validate_lmd(body)]


def widget(name: str, **cfg) -> str:
    return f"```widget {name}\n{yaml.safe_dump(cfg, allow_unicode=True)}```\n"


def test_expressions_parse_and_report_names():
    assert expr_names("a*x^2 + max(b, pi) - 2") == {"a", "x", "b"}
    assert expr_names(3) == set()
    for bad in ["", "1 +", "(1", "foo(1)", "max()", "sqrt(1, 2)", "2 x", "x; y", "a.b"]:
        with pytest.raises(ExprError):
            expr_names(bad)


def test_num_and_out_in_prose():
    ok = '## S\n\nIf k is :num[3]{#k min=1 max=5 step=1}, area :out{e="k*k"}.\n'
    assert codes(ok) == []
    assert codes("## S\n\n:num[9]{#k min=1 max=5}\n") == ["tangle-config"]
    assert codes("## S\n\n:num[1]{#pi min=0 max=5}\n") == ["tangle-name"]
    assert codes('## S\n\n:out{e="q+1"}\n') == ["tangle-undefined"]
    assert codes('## S\n\n:num[1]{#k min=0 max=5} :out{e="k+"}\n') == ["tangle-expr"]
    # Variables must be declared before use, also across lines.
    assert codes('## S\n\n:out{e="k"}\n\n:num[1]{#k min=0 max=5}\n') == ["tangle-undefined"]


def test_plot_formula_and_planes_share_variables():
    body = (
        "## S\n\n:num[2]{#d min=-4 max=4}\n\n"
        + widget(
            "plot",
            id="p1",
            fns=["a*x^2 + d", {"f": "x", "label": "line"}],
            params={"a": [-2, 2, 0.5, 1]},
            points=[[1, "a+d"]],
            trace={"fn": 0, "var": "a"},
        )
        + "\n"
        + widget("formula", id="f1", tex=r"y = \var{a}x^2 + \var{d}")
        + "\n"
        + widget("planes3d", id="s1", planes=[[1, 0, 0, 1], [0, 1, 0, "a"], [0, 0, 1, "d"]])
    )
    assert codes(body) == []
    bad = widget("plot", id="p", fns=["q*x"], params={"a": [3, 1, 1]}) + widget(
        "formula", id="f", tex=r"\var{z}"
    )
    assert [i.message for i in validate_lmd(bad)] == [
        "param 'a' must be [min, max, step, default]",
        "fns[0] uses unknown variable 'q'",
        "formula uses 'z' before it is defined",
    ]


def test_matrix_widgets_and_hotspot():
    assert codes(widget("matmul", id="m", a=[[1, 2], [3, 4]], b=[[0, 1], [1, 0]])) == []
    assert codes(widget("matmul", id="m", a=[[1, 2]], b=[[1, 2]])) == ["widget-config"]
    assert codes(widget("cofactor", id="c", matrix=[[1, 2, 0], [3, -1, 2], [0, 1, 4]])) == []
    assert codes(widget("cofactor", id="c", matrix=[[1, 2, 3]])) == ["widget-config"]
    assert codes(widget("cofactor", id="c", matrix=[[1, 2], [3, 4]], along="r3")) == [
        "widget-config"
    ]
    hs = dict(
        id="h",
        diagram={"items": [{"grid": 1}]},
        regions=[{"id": "a", "rect": [0, 0, 10, 10], "label": "A"}],
        answer="a",
    )
    assert codes(widget("hotspot", **hs)) == []
    assert codes(widget("hotspot", **{**hs, "answer": "b"})) == ["widget-config"]
    assert codes(widget("hotspot", **{**hs, "regions": [{"id": "a", "rect": [0, 0, 200, 10]}]}))
    assert codes(widget("hotspot", id="h", regions=hs["regions"], answer="a")) == ["widget-config"]


def test_english_twin_translates_only_text_fields():
    fa = widget(
        "plot",
        id="p1",
        fns=[{"f": "x^2", "label": "سهمی"}, "x"],
        params={"a": [0, 1, 1, 0]},
    ) + widget(
        "hotspot",
        id="h",
        prompt="بزن",
        diagram={"items": [{"grid": 1}]},
        regions=[{"id": "a", "rect": [0, 0, 10, 10], "label": "نوک"}],
        answer="a",
    )
    en = widget("plot", id="p1", fns=[{"label": "parabola"}, {"label": "line"}]) + widget(
        "hotspot", id="h", prompt="Tap", regions=[{"label": "tip"}]
    )
    merged, issues = merge_neutral(fa, en)
    assert issues == []
    blocks = [yaml.safe_load(b.split("\n", 1)[1]) for b in merged.split("```")[1::2]]
    plot, hotspot = blocks
    assert plot["fns"] == [{"f": "x^2", "label": "parabola"}, {"f": "x", "label": "line"}]
    assert plot["params"] == {"a": [0, 1, 1, 0]}
    assert hotspot["prompt"] == "Tap"
    assert hotspot["regions"] == [{"id": "a", "rect": [0, 0, 10, 10], "label": "tip"}]
