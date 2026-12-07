"""The `pylab` lesson fence: validation, parity and the bilingual merge."""

from __future__ import annotations

import pytest
import yaml

from apps.composition.lmd import validate_lmd
from apps.composition.lmd_bundle import check_parity, data_fences, fence_ids, merge_neutral

CODE = "def f(x):\n    return x * x\n\nprint(f(3))\n"
FA = """## آزمایش

```pylab
id: lab-1
title: "مربع"
caption: "حدس بزن."
timeout: 5
code: |
  def f(x):
      return x * x

  print(f(3))
output: |
  9
```
"""
EN = """## Lab

```pylab
id: lab-1
title: "Square"
caption: "Guess first."
```
"""


def _fence(**changes) -> str:
    data = {"id": "lab-1", "title": "t", "code": "print(1)", "output": "1", **changes}
    data = {k: v for k, v in data.items() if v is not None}
    return f"## s\n\n```pylab\n{yaml.safe_dump(data)}```\n"


def test_a_valid_fence_passes():
    assert validate_lmd(FA) == []


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"id": None}, "pylab-missing-field"),
        ({"title": None}, "pylab-missing-field"),
        ({"code": "  "}, "pylab-missing-field"),
        ({"output": None}, "pylab-missing-field"),
        ({"code": "x" * 4001}, "pylab-too-long"),
        ({"output": "x" * 4001}, "pylab-too-long"),
        ({"timeout": 0}, "pylab-bad-timeout"),
        ({"timeout": 31}, "pylab-bad-timeout"),
        ({"timeout": True}, "pylab-bad-timeout"),
    ],
)
def test_bad_fields_are_reported(changes, code):
    assert [i.code for i in validate_lmd(_fence(**changes))] == [code]


def test_a_non_mapping_is_reported():
    assert [i.code for i in validate_lmd("## s\n\n```pylab\n- a\n```\n")] == ["yaml-error"]


def test_ids_are_unique_in_a_lesson():
    body = _fence() + _fence()
    assert "duplicate-id" in [i.code for i in validate_lmd(body)]
    assert fence_ids(_fence()) == ["lab-1"]


def test_english_takes_code_and_output_from_persian():
    merged, issues = merge_neutral(FA, EN)
    assert issues == []
    assert validate_lmd(merged) == []
    data = data_fences(merged)[0][1]
    assert data["code"] == CODE
    assert data["output"] == "9"
    assert data["timeout"] == 5
    assert (data["title"], data["caption"]) == ("Square", "Guess first.")
    # Block style keeps the code readable and parser-independent.
    assert "code: |\n  def f(x):\n      return x * x\n" in merged


def test_english_may_not_change_the_code():
    changed = EN.replace('caption: "Guess first."', 'code: "print(2)"')
    assert [i.code for i in merge_neutral(FA, changed)[1]] == ["NEUTRAL_MISMATCH"]


def test_a_missing_english_fence_breaks_parity():
    assert [i.code for i in check_parity(FA, "## Lab\n")] == ["FENCE_SEQ"]
