"""Learning v2 P6-08: the scene widget config is checked on the server."""

import yaml

from apps.composition.lmd import validate_lmd


def messages(**cfg) -> list[str]:
    body = f"```widget scene\n{yaml.safe_dump(cfg, allow_unicode=True)}```\n"
    return [i.message for i in validate_lmd(body)]


GOOD = {
    "id": "s1",
    "w": 420,
    "h": 250,
    "params": {"d": [2, 20, 0.5, 6]},
    "time": {"period": 7, "still": 0.5},
    "calc": {"dd": "d*(1+0.3*sin(2*pi*t))"},
    "items": [
        {"circle": ["dd*10", 100, 8], "fill": 1},
        {"curve": {"x": "u*100", "y": "50+10*sin(u*9)", "u": [0, 1]}, "c": "ink"},
        {"text": [10, 20, "d = {dd|1}"], "size": 12},
        {"g": [{"rect": [0, 0, 10, 10], "fill": "soft"}], "at": ["dd", 50]},
    ],
}


def test_a_good_scene_passes():
    assert messages(**GOOD) == []


def test_unknown_variable_and_stray_u():
    bad = {**GOOD, "items": [{"circle": ["zz", 1, 2]}, {"rect": ["u", 0, 1, 1]}]}
    out = messages(**bad)
    assert any("zz" in m for m in out)
    assert any("'u'" in m for m in out)


def test_colour_limits_and_time():
    assert any(
        "colour" in m
        for m in messages(**{**GOOD, "items": [{"rect": [0, 0, 1, 1], "fill": "pink"}]})
    )
    assert any("160" in m for m in messages(**{**GOOD, "items": [{"rect": [0, 0, 1, 1]}] * 161}))
    assert any("time.period" in m for m in messages(**{**GOOD, "time": {"period": 99}}))
    assert any("repeats" in m for m in messages(**{**GOOD, "calc": {"d": "1"}}))


def test_english_twin_takes_only_the_text_of_scene_items():
    from apps.composition.lmd_bundle import merge_neutral

    fa = {
        **GOOD,
        "caption": "fa",
        "items": [{"circle": [1, 2, 3], "fill": 1}, {"text": [1, 2, "سلام"]}],
    }
    en = {
        **GOOD,
        "caption": "en",
        "items": [{"circle": [1, 2, 3], "fill": 1}, {"text": [1, 2, "hello"]}],
    }

    def body(cfg):
        return f"```widget scene\n{yaml.safe_dump(cfg, allow_unicode=True)}```\n"

    merged, issues = merge_neutral(body(fa), body(en))
    assert issues == []
    assert "hello" in merged and "سلام" not in merged
