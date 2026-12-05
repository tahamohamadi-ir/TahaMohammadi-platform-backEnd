"""LMD checks for the phase 7 neuro widgets (Learning v2 P6-07).

Mirrors the public site's models (``src/learning/widgets/brainmap-model.ts``,
``signal-model.ts`` and ``lif-model.ts``) so a lesson that would lose one of
these widgets at build time is rejected at import instead:

* ``brainmap`` names regions of a built-in atlas (three views); quiz answers
  must name a listed region;
* ``signal`` builds a trace from 1–6 sines with noise and artifacts that
  must fit below half the trace's sample rate;
* ``lif`` needs physiological numbers in range (threshold above rest, reset
  below threshold, current inside its slider range).
"""

from __future__ import annotations

import math

VIEWS = ("lateral", "medial", "eeg1020", "eye", "ear", "pathway", "deep")
_LOBES = ("frontal", "parietal", "temporal", "occipital", "cerebellum", "brainstem")
ATLAS = {
    "lateral": frozenset(
        _LOBES
        + (
            "prefrontal",
            "motor",
            "somatosensory",
            "broca",
            "a1",
            "wernicke",
            "ppc",
            "v1",
            "it",
        )
    ),
    "medial": frozenset(
        _LOBES
        + (
            "prefrontal",
            "cingulate",
            "corpus-callosum",
            "thalamus",
            "hypothalamus",
            "amygdala",
            "hippocampus",
            "v1",
            "reticular",
        )
    ),
    "eeg1020": frozenset(
        (
            "Fp1",
            "Fp2",
            "F7",
            "F3",
            "Fz",
            "F4",
            "F8",
            "T7",
            "C3",
            "Cz",
            "C4",
            "T8",
            "P7",
            "P3",
            "Pz",
            "P4",
            "P8",
            "O1",
            "O2",
            "A1",
            "A2",
        )
    ),
    "eye": frozenset(
        (
            "vitreous",
            "retina",
            "choroid",
            "sclera",
            "optic-nerve",
            "fovea",
            "cornea",
            "aqueous",
            "ciliary",
            "iris",
            "pupil",
            "lens",
        )
    ),
    "ear": frozenset(
        (
            "middle-ear",
            "pinna",
            "canal",
            "eardrum",
            "malleus",
            "incus",
            "stapes",
            "vestibule",
            "canals",
            "nerve",
            "cochlea",
            "eustachian",
        )
    ),
    "pathway": frozenset(
        (
            "retina",
            "optic-nerve",
            "chiasm",
            "optic-tract",
            "lgn",
            "colliculus",
            "radiation",
            "v1",
        )
    ),
    "deep": frozenset(
        (
            "frontal",
            "parietal",
            "occipital",
            "temporal",
            "corpus-callosum",
            "thalamus",
            "hypothalamus",
            "pituitary",
            "amygdala",
            "hippocampus",
            "midbrain",
            "pons",
            "medulla",
            "cerebellum",
        )
    ),
}
EEG_ALIAS = {"T3": "T7", "T4": "T8", "T5": "P7", "T6": "P8"}
EXPLODE_VIEWS = ("lateral", "medial", "eye", "ear", "deep")

FILTERS = (
    "none",
    "delta",
    "theta",
    "alpha",
    "beta",
    "gamma",
    "notch",
    "lowpass",
    "highpass",
)
ARTIFACTS = ("blink", "line", "muscle")
SIGNAL_CONTROLS = ("amps", "freqs", "noise", "filter", "artifacts", "sampling")
LIF_CONTROLS = ("current", "tau", "threshold", "noise")
SAMPLES = 512

Problems = list[tuple[str, str]]


def _num(v) -> float | None:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _bad(problems: Problems, message: str) -> None:
    problems.append(("widget-config", message))


def check_brainmap(data: dict, problems: Problems) -> None:
    view = data.get("view", "lateral")
    if view not in VIEWS:
        _bad(problems, f"view must be one of {', '.join(VIEWS)}")
        view = "lateral"
    known = set(ATLAS[view]) | (set(EEG_ALIAS) if view == "eeg1020" else set())

    def canon(x) -> str:
        x = str(x)
        return EEG_ALIAS.get(x, x) if view == "eeg1020" else x

    mode = data.get("mode", "explore")
    if mode not in ("explore", "quiz"):
        _bad(problems, "mode must be explore or quiz")
    regions = data.get("regions")
    if regions is None and view == "eeg1020":
        regions = [r for r in ATLAS["eeg1020"] if r not in ("A1", "A2")]
    listed: list[str] = []
    if not isinstance(regions, list) or not regions:
        _bad(problems, "regions must be a list of region ids or { id, label, note }")
        regions = []
    for r in regions:
        o = {"id": r} if isinstance(r, str) else (r if isinstance(r, dict) else {})
        rid = str(o.get("id", ""))
        if rid not in known:
            _bad(problems, f"unknown region '{rid}' for view {view}")
            continue
        if canon(rid) in listed:
            _bad(problems, f"region '{rid}' is listed twice")
            continue
        listed.append(canon(rid))
        if view != "eeg1020" and not o.get("label"):
            _bad(problems, f"region '{rid}' needs a label")
    arrows = data.get("arrows")
    if arrows is not None and not isinstance(arrows, list):
        _bad(problems, "arrows must be a list of { from, to, label }")
    for a in arrows if isinstance(arrows, list) else []:
        a = a if isinstance(a, dict) else {}
        f, t = str(a.get("from", "")), str(a.get("to", ""))
        if f not in known or t not in known or canon(f) == canon(t):
            _bad(problems, "each arrow needs from and to: two different region ids")
    questions = data.get("questions")
    count = 0
    for q in questions if isinstance(questions, list) else []:
        q = q if isinstance(q, dict) else {}
        answer = q.get("answer")
        answers = [
            canon(x) for x in (answer if isinstance(answer, list) else [answer]) if x is not None
        ]
        if not q.get("prompt") or not answers or not all(x in listed for x in answers):
            _bad(problems, "each question needs a prompt and an answer that names a listed region")
            continue
        count += 1
    if mode == "quiz" and not count:
        _bad(problems, "quiz mode needs questions: [{ prompt, answer }]")
    for key in ("explode", "flow", "measure", "model3d"):
        if key in data and not isinstance(data[key], bool):
            _bad(problems, f"{key} must be true or false")
    if data.get("explode") is True and view not in EXPLODE_VIEWS:
        _bad(problems, f"explode works in the {', '.join(EXPLODE_VIEWS)} views")
    if data.get("measure") is True and view != "eeg1020":
        _bad(problems, "measure works in the eeg1020 view")
    if data.get("model3d") is True and view != "deep":
        _bad(problems, "model3d works in the deep view")


def check_signal(data: dict, problems: Problems) -> None:
    comps = data.get("components")
    freqs: list[float] = []
    if not isinstance(comps, list) or not 1 <= len(comps) <= 6:
        _bad(problems, "components must be a list of 1 to 6 { f, a } sines")
        comps = []
    for i, c in enumerate(comps):
        c = c if isinstance(c, dict) else {}
        f, a = _num(c.get("f")), _num(c.get("a", 1))
        if f is None or not 0 <= f <= 120 or a is None or not 0 <= a <= 100:
            _bad(problems, f"components[{i}] needs f in 0..120 Hz and a in 0..100 (amplitude)")
        else:
            freqs.append(f)
    noise = _num(data.get("noise", 0))
    if noise is None or not 0 <= noise <= 50:
        _bad(problems, "noise must be a number from 0 to 50")
    duration = _num(data.get("duration", 2))
    if duration is None or not 0.5 <= duration <= 4:
        _bad(problems, "duration must be 0.5 to 4 seconds")
        duration = 2.0
    if data.get("view", "both") not in ("time", "spectrum", "both"):
        _bad(problems, "view must be time, spectrum or both")
    if data.get("filter", "none") not in FILTERS:
        _bad(problems, f"filter must be one of {', '.join(FILTERS)}")
    line = data.get("line", 50)
    if line not in (50, 60) or isinstance(line, bool):
        _bad(problems, "line must be 50 or 60 (Hz)")
        line = 50
    cutoff = _num(data.get("cutoff", 30))
    if cutoff is None or not 0 < cutoff <= 120:
        _bad(problems, "cutoff must be a frequency in 0..120 Hz")
    artifacts = data.get("artifacts", [])
    if not isinstance(artifacts, list):
        _bad(problems, f"artifacts must be a list of {', '.join(ARTIFACTS)}")
        artifacts = []
    for a in artifacts:
        if a not in ARTIFACTS:
            _bad(problems, f"unknown artifact '{a}'")
    sampling = data.get("sampling")
    if sampling is not None and (_num(sampling) is None or not 2 <= sampling <= 200):
        _bad(problems, "sampling must be a rate in 2..200 Hz")
        sampling = None
    nyquist = SAMPLES / duration / 2
    top = max(freqs + ([float(line)] if "line" in artifacts else []) + [0.0])
    if top >= nyquist:
        _bad(
            problems,
            f"with duration {duration:g} s the trace holds frequencies below {nyquist:g} Hz",
        )
    controls = data.get("controls")
    if controls is not None:
        if not isinstance(controls, list):
            _bad(problems, f"controls must be a list of {', '.join(SIGNAL_CONTROLS)}")
            controls = []
        for c in controls:
            if c not in SIGNAL_CONTROLS:
                _bad(problems, f"unknown control '{c}'")
        if "sampling" in controls and not sampling:
            _bad(problems, "the sampling control needs a starting sampling rate")
    fmax = data.get("fmax")
    if fmax is not None and (_num(fmax) is None or not 5 <= fmax <= nyquist):
        _bad(problems, f"fmax must be 5 to {nyquist:g} Hz")
    for key in ("sweep", "stack"):
        if key in data and not isinstance(data[key], bool):
            _bad(problems, f"{key} must be true or false")


def check_lif(data: dict, problems: Problems) -> None:
    rng = data.get("range", [0, 4])
    lo, hi = 0.0, 4.0
    if (
        not isinstance(rng, list)
        or len(rng) != 2
        or any(_num(v) is None for v in rng)
        or not -10 <= rng[0] < rng[1] <= 20
    ):
        _bad(problems, "range must be [min, max] current in nA, within -10..20")
    else:
        lo, hi = float(rng[0]), float(rng[1])

    def n(key: str, default: float, low: float, high: float, what: str) -> float:
        v = _num(data.get(key, default))
        if v is None or not low <= v <= high:
            _bad(problems, f"{key} must be {what} from {low:g} to {high:g}")
            return default
        return v

    n("current", 2, lo, hi, "a current (nA) inside range")
    n("tau", 10, 1, 100, "a time constant (ms)")
    n("r", 10, 1, 100, "a resistance (MΩ)")
    vrest = n("vrest", -70, -90, -40, "a resting potential (mV)")
    vth = n("vth", -55, -80, -20, "a threshold (mV)")
    vreset = n("vreset", -75, -100, -40, "a reset potential (mV)")
    n("refractory", 2, 0, 20, "a refractory time (ms)")
    n("duration", 200, 20, 1000, "a duration (ms)")
    n("noise", 0, 0, 10, "a noise level (mV)")
    if vth <= vrest:
        _bad(problems, "vth must be above vrest")
    if vreset >= vth:
        _bad(problems, "vreset must be below vth")
    if data.get("input", "constant") not in ("constant", "step"):
        _bad(problems, "input must be constant or step")
    controls = data.get("controls")
    if controls is not None:
        if not isinstance(controls, list):
            _bad(problems, f"controls must be a list of {', '.join(LIF_CONTROLS)}")
            controls = []
        for c in controls:
            if c not in LIF_CONTROLS:
                _bad(problems, f"unknown control '{c}'")


ERP_END = 600


def check_erp(data: dict, problems: Problems) -> None:
    trials = data.get("trials", 64)
    n = 64
    if (
        isinstance(trials, bool)
        or not isinstance(trials, int | float)
        or trials != int(trials)
        or not 2 <= trials <= 400
    ):
        _bad(problems, "trials must be a whole number from 2 to 400")
    else:
        n = int(trials)
    noise = _num(data.get("noise", 10))
    if noise is None or not 0 <= noise <= 50:
        _bad(problems, "noise must be 0 to 50 (µV)")
    peaks = data.get("peaks")
    if peaks is not None:
        if not isinstance(peaks, list) or not 1 <= len(peaks) <= 6:
            _bad(problems, "peaks must be a list of 1 to 6 { t, a, w, label }")
            peaks = []
        for i, p in enumerate(peaks):
            p = p if isinstance(p, dict) else {}
            t, a, w = _num(p.get("t")), _num(p.get("a")), _num(p.get("w", 20))
            if (
                t is None
                or not 0 <= t <= ERP_END - 20
                or a is None
                or abs(a) > 30
                or w is None
                or not 5 <= w <= 150
            ):
                _bad(
                    problems,
                    f"peaks[{i}] needs t in 0..{ERP_END - 20} ms, a in -30..30 µV"
                    " and w in 5..150 ms",
                )
    start = data.get("start")
    if start is not None and (_num(start) is None or not 1 <= start <= n):
        _bad(problems, "start must be 1 to trials")
