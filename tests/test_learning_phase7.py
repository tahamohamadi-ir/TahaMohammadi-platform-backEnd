"""Learning v2 P6-07: brainmap, signal and lif widget configs and twins."""

import yaml

from apps.composition.lmd import CONTRACT, validate_lmd
from apps.composition.lmd_bundle import merge_neutral


def messages(body: str) -> list[str]:
    return [i.message for i in validate_lmd(body)]


def widget(name: str, **cfg) -> str:
    return f"```widget {name}\n{yaml.safe_dump(cfg, allow_unicode=True)}```\n"


def test_contract_marks_the_neuro_widgets_ready():
    ready = {w["name"]: w for w in CONTRACT["widgets"] if w["status"] == "ready"}
    for name, element in (("brainmap", "lx-brainmap"), ("signal", "lx-signal"), ("lif", "lx-lif")):
        assert ready[name]["element"] == element
        assert ready[name]["snippet"]


def test_contract_snippets_pass():
    for w in CONTRACT["widgets"]:
        if w["name"] in ("brainmap", "signal", "lif"):
            body = w["snippet"].replace(":::stage\n", "").replace(":::\n", "")
            assert messages(body) == [], w["name"]


def test_brainmap():
    explore = widget(
        "brainmap",
        id="b1",
        regions=[{"id": "v1", "label": "V1", "note": "first stop"}, {"id": "it", "label": "IT"}],
        arrows=[{"from": "v1", "to": "it", "label": "what"}],
    )
    assert messages(explore) == []
    quiz = widget(
        "brainmap",
        id="b2",
        view="eeg1020",
        mode="quiz",
        questions=[{"prompt": "left temporal", "answer": "T3"}],
    )
    assert messages(quiz) == []
    assert messages(
        widget(
            "brainmap",
            id="b3",
            mode="quiz",
            regions=["frontal", "nowhere"],
            questions=[{"prompt": "?", "answer": "parietal"}],
        )
    ) == [
        "region 'frontal' needs a label",
        "unknown region 'nowhere' for view lateral",
        "each question needs a prompt and an answer that names a listed region",
        "quiz mode needs questions: [{ prompt, answer }]",
    ]
    assert messages(widget("brainmap", id="b4", view="top", regions=[])) == [
        "view must be one of lateral, medial, eeg1020, eye, ear, pathway, deep",
        "regions must be a list of region ids or { id, label, note }",
    ]
    # Medial regions are not on the lateral atlas.
    assert messages(widget("brainmap", id="b5", regions=[{"id": "thalamus", "label": "T"}])) == [
        "unknown region 'thalamus' for view lateral"
    ]


def test_signal():
    ok = widget(
        "signal",
        id="s1",
        components=[{"f": 10, "a": 2, "label": "alpha"}, {"f": 20, "a": 1}],
        noise=0.3,
        bands=True,
        filter="notch",
        artifacts=["blink", "line"],
        sampling=40,
        controls=["amps", "filter", "artifacts", "sampling"],
    )
    assert messages(ok) == []
    assert messages(widget("signal", id="s2")) == [
        "components must be a list of 1 to 6 { f, a } sines"
    ]
    assert messages(
        widget(
            "signal",
            id="s3",
            components=[{"f": 100}],
            duration=4,
            filter="mu",
            artifacts=["sneeze"],
            controls=["sampling"],
        )
    ) == [
        "filter must be one of none, delta, theta, alpha, beta, gamma, notch, lowpass, highpass",
        "unknown artifact 'sneeze'",
        "with duration 4 s the trace holds frequencies below 64 Hz",
        "the sampling control needs a starting sampling rate",
    ]


def test_lif():
    assert messages(widget("lif", id="l1", current=2, range=[0, 4], fi=True)) == []
    assert messages(
        widget("lif", id="l2", current=9, vth=-80, input="ramp", controls=["gain"])
    ) == [
        "current must be a current (nA) inside range from 0 to 4",
        "vth must be above vrest",
        "vreset must be below vth",
        "input must be constant or step",
        "unknown control 'gain'",
    ]


def test_english_twin_carries_only_labels():
    fa = (
        "## S\n\n"
        + widget(
            "brainmap",
            id="b",
            mode="quiz",
            prompt="بزن",
            view="eeg1020",
            regions=[{"id": "C3", "label": "سی۳", "note": "حرکتی"}, "Cz"],
            arrows=[{"from": "C3", "to": "Cz", "label": "به"}],
            questions=[{"prompt": "حرکتی؟", "answer": "C3"}],
        )
        + "\n"
        + widget("signal", id="s", components=[{"f": 10, "a": 2, "label": "آلفا"}])
    )
    en = (
        "## S\n\n"
        + widget(
            "brainmap",
            id="b",
            prompt="Tap",
            regions=[{"id": "C3", "label": "C3", "note": "motor"}, {"label": "vertex"}],
            arrows=[{"label": "to"}],
            questions=[{"prompt": "Motor?"}],
        )
        + "\n"
        + widget("signal", id="s", components=[{"label": "alpha"}])
    )
    merged, issues = merge_neutral(fa, en)
    assert issues == []
    bm = yaml.safe_load(merged.split("```widget brainmap\n", 1)[1].split("```", 1)[0])
    sig = yaml.safe_load(merged.split("```widget signal\n", 1)[1].split("```", 1)[0])
    assert bm["mode"] == "quiz" and bm["prompt"] == "Tap"
    assert bm["regions"] == [
        {"id": "C3", "label": "C3", "note": "motor"},
        {"id": "Cz", "label": "vertex"},
    ]
    assert bm["arrows"] == [{"from": "C3", "to": "Cz", "label": "to"}]
    assert bm["questions"] == [{"prompt": "Motor?", "answer": "C3"}]
    assert sig["components"] == [{"f": 10, "a": 2, "label": "alpha"}]
    assert validate_lmd(merged) == []


def test_motion_options():
    eye = widget(
        "brainmap",
        id="e",
        view="eye",
        explode=True,
        regions=[{"id": "lens", "label": "Lens"}, {"id": "fovea", "label": "Fovea"}],
    )
    assert messages(eye) == []
    path = widget(
        "brainmap",
        id="p",
        view="pathway",
        flow=True,
        regions=[{"id": "chiasm", "label": "X"}, {"id": "lgn", "label": "LGN"}],
    )
    assert messages(path) == []
    inner = widget(
        "brainmap",
        id="i",
        view="deep",
        explode=True,
        model3d=True,
        regions=[{"id": "thalamus", "label": "T"}, {"id": "pons", "label": "P"}],
    )
    assert messages(inner) == []
    assert messages(widget("brainmap", id="m", view="eeg1020", measure=True)) == []
    assert messages(
        widget(
            "brainmap",
            id="b",
            view="eeg1020",
            explode=True,
            flow="yes",
        )
    ) == [
        "flow must be true or false",
        "explode works in the lateral, medial, eye, ear, deep views",
    ]
    assert messages(
        widget("brainmap", id="c", measure=True, regions=[{"id": "v1", "label": "V1"}])
    ) == ["measure works in the eeg1020 view"]
    assert messages(
        widget("brainmap", id="e", view="eye", model3d=True, regions=[{"id": "lens", "label": "L"}])
    ) == ["model3d works in the deep view"]
    assert messages(widget("brainmap", id="d", view="ear", regions=[{"id": "lens"}])) == [
        "unknown region 'lens' for view ear"
    ]
    assert messages(widget("signal", id="s", components=[{"f": 10}], sweep=True, stack=True)) == []


def test_erp():
    for name in ("erp",):
        ready = {w["name"]: w for w in CONTRACT["widgets"] if w["status"] == "ready"}
        assert ready[name]["element"] == "lx-erp"
        body = ready[name]["snippet"].replace(":::stage\n", "").replace(":::\n", "")
        assert messages(body) == []
    assert messages(widget("erp", id="e1", trials=40, noise=8, start=4)) == []
    assert messages(
        widget("erp", id="e2", trials=1, noise=60, peaks=[{"t": 900, "a": 2}], start=5)
    ) == [
        "trials must be a whole number from 2 to 400",
        "noise must be 0 to 50 (µV)",
        "peaks[0] needs t in 0..580 ms, a in -30..30 µV and w in 5..150 ms",
    ]
