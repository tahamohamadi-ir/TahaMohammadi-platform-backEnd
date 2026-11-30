"""LMD Bundle v2 parser, parity, merge and lint (Learning v2 plan B1-01..03, B1-08)."""

from pathlib import Path

import pytest
import yaml
from django.core.management import call_command

from apps.composition.lmd import validate_lmd
from apps.composition.lmd_bundle import check_bundle, merge_neutral, parse_bundle
from apps.composition.lmd_lint import lint_lesson

FIXTURES = Path(__file__).parent / "fixtures" / "lmd-bundle-v2"
CODES = sorted(p.stem.removeprefix("invalid-") for p in FIXTURES.glob("invalid-*.txt"))


def _codes(result) -> set[str]:
    codes = {e.code for e in result.errors}
    for lesson in result.lessons:
        codes |= {e.code for e in lesson.errors}
    return codes


@pytest.mark.parametrize("name", ["valid-minimal", "valid-full"])
def test_valid_bundles_pass(name):
    result = check_bundle((FIXTURES / f"{name}.txt").read_text(encoding="utf-8"))
    assert result.ok, result.report()
    for lesson in result.lessons:
        assert set(lesson.bodies) == {"fa", "en"}
        for body in lesson.bodies.values():
            assert validate_lmd(body) == []


def test_every_error_code_has_a_fixture():
    assert len(CODES) == 13


@pytest.mark.parametrize("code", CODES)
def test_invalid_fixture_reports_its_code(code):
    result = check_bundle(
        (FIXTURES / f"invalid-{code}.txt").read_text(encoding="utf-8"), lint=False
    )
    assert not result.ok
    # Honest knock-on errors: '# Step' also drops a step; '@@@ section' drops the chapter.
    knock_on = {"LMD_INVALID": {"STEP_COUNT"}, "BAD_STRUCTURE": {"UNKNOWN_CHAPTER"}}
    assert _codes(result) == {code} | knock_on.get(code, set()), result.report()


def test_english_quiz_gets_neutral_fields_from_persian():
    fa = '```quiz\nid: q1\ntype: mcq\nprompt: "؟"\nchoices: ["الف", "ب"]\nanswer: 1\n```\n'
    en = '```quiz\nid: q1\nprompt: "?"\nchoices: ["A", "B"]\n```\n'
    merged, issues = merge_neutral(fa, en)
    assert issues == []
    data = yaml.safe_load(merged.split("```")[1].removeprefix("quiz\n"))
    assert data == {"id": "q1", "type": "mcq", "prompt": "?", "choices": ["A", "B"], "answer": 1}


def test_english_cards_merge_by_id():
    fa = '```cards\n- id: c1\n  kind: why\n  q: "س"\n  a: "ج"\n```\n'
    en = '```cards\n- id: c1\n  q: "Q"\n  a: "A"\n```\n'
    merged, issues = merge_neutral(fa, en)
    assert issues == []
    assert "kind: why" in merged and "Q" in merged


def test_at_signs_inside_a_fence_are_body_text():
    text = (FIXTURES / "valid-minimal.txt").read_text(encoding="utf-8")
    text = text.replace("## ", "```text\n@@@ lesson\n```\n\n## ", 1)
    bundle, issues = parse_bundle(text)
    assert bundle is not None and len(bundle.lessons) == 1
    assert not [i for i in issues if i.code == "BAD_STRUCTURE"]


def test_lmd_invalid_line_points_into_the_bundle():
    text = (FIXTURES / "invalid-LMD_INVALID.txt").read_text(encoding="utf-8")
    result = check_bundle(text, lint=False)
    issue = next(e for les in result.lessons for e in les.errors if e.code == "LMD_INVALID")
    assert text.split("\n")[issue.line - 1].startswith("# ")


def test_known_course_chapters_satisfy_lesson_chapter():
    text = (FIXTURES / "invalid-UNKNOWN_CHAPTER.txt").read_text(encoding="utf-8")
    lesson_chapter = check_bundle(text, lint=False).lessons[0].chapter
    assert check_bundle(text, known_chapters={lesson_chapter}, lint=False).ok


def test_lint_flags_a_bare_lesson_and_passes_a_rich_one():
    codes = {i.code for i in lint_lesson("## Step\n\nJust text.\n")}
    assert {"LINT_NO_STAGE", "LINT_FEW_QUIZ", "LINT_NO_SUMMARY", "LINT_FEW_CARDS"} <= codes
    seed = Path(__file__).parent / "fixtures" / "learning"
    rich = next(seed.glob("*.fa.lmd")).read_text(encoding="utf-8")
    assert "LINT_NO_SUMMARY" not in {i.code for i in lint_lesson(rich)}


def test_check_command_json(capsys):
    call_command("lmd_bundle_check", str(FIXTURES / "valid-minimal.txt"), "--json")
    assert '"ok": true' in capsys.readouterr().out
    with pytest.raises(SystemExit):
        call_command("lmd_bundle_check", str(FIXTURES / "invalid-DUP_SLUG.txt"))


def test_real_chapter_bundle_is_clean():
    """Lessons 4.1-4.2, written through the v2 pipeline (Learning v2 Q1)."""
    path = Path(__file__).parent / "fixtures" / "learning" / "ch4-41-42.bundle.txt"
    result = check_bundle(path.read_text(encoding="utf-8"))
    assert result.ok, result.report()
    assert [lesson.slug for lesson in result.lessons] == ["vectors-in-rn", "vector-spaces"]
    # Written before the predict box existed (Learning v2 P3-02): that is its only warning.
    for lesson in result.lessons:
        assert {w.code for w in lesson.warnings} <= {"LINT_NO_PREDICT"}


def test_english_chart_takes_labels_and_keeps_persian_numbers():
    fa = (
        '```chart\nid: c1\nkind: bar\nx: ["الف", "ب"]\n'
        'series:\n  - {name: "نمره", values: [1, 2]}\nalt: "نمودار"\n```\n'
    )
    en = '```chart\nid: c1\nx: ["A", "B"]\nseries:\n  - {name: "Score"}\nalt: "Chart"\n```\n'
    merged, issues = merge_neutral(fa, en)
    assert issues == []
    data = yaml.safe_load(merged.split("```")[1].removeprefix("chart\n"))
    assert data["x"] == ["A", "B"]
    assert data["series"] == [{"name": "Score", "values": [1, 2]}]
    assert data["kind"] == "bar"
    bad = en.replace('{name: "Score"}', '{name: "Score", values: [9, 9]}')
    assert [i.code for i in merge_neutral(fa, bad)[1]] == ["NEUTRAL_MISMATCH"]
