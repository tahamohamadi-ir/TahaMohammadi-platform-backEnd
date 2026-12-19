"""Catalog and validation of kind="page" section blocks."""

import pytest

from apps.composition.blocks import (
    KIND_PAGE,
    PAGE_BLOCK_TYPES,
    BlockValidationError,
    allowed_block_types,
    composition_schema,
    validate_block_settings,
)


def _valid(block_type, settings):
    validate_block_settings(block_type, settings, kind=KIND_PAGE)


def _invalid(block_type, settings):
    with pytest.raises(BlockValidationError):
        validate_block_settings(block_type, settings, kind=KIND_PAGE)


def test_page_catalog_has_fourteen_types():
    assert allowed_block_types(KIND_PAGE) == PAGE_BLOCK_TYPES
    schema = composition_schema(KIND_PAGE)
    assert schema["kind"] == "page"
    assert [spec["type"] for spec in schema["blockTypes"]] == PAGE_BLOCK_TYPES
    assert len(PAGE_BLOCK_TYPES) == 15
    assert "education_showcase" in PAGE_BLOCK_TYPES
    assert all(spec["labelFa"] for spec in schema["blockTypes"])


def test_story_and_landing_catalogs_are_unchanged():
    assert "page_hero" not in allowed_block_types("story")
    assert "page_hero" not in allowed_block_types("landing")
    assert composition_schema("story")["kind"] == "story"


def test_hero_requires_a_title():
    _invalid("page_hero", {"lead": "x"})
    _invalid("page_hero", {"title": "   "})
    _valid("page_hero", {"title": "From a question to an answer"})


def test_unknown_setting_is_rejected():
    _invalid("page_hero", {"title": "x", "surprise": "y"})


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "//evil.example", "ftp://x", "mailto:a@b.c"]
)
def test_unsafe_link_is_rejected(url):
    _invalid("page_hero", {"title": "x", "primaryUrl": url})


@pytest.mark.parametrize("url", ["", "/en/projects/", "https://example.org/cv.pdf"])
def test_safe_link_is_accepted(url):
    _valid("page_hero", {"title": "x", "primaryUrl": url})


def _view(kind="bars"):
    return {"tab": "Ask", "question": "How many?", "sql": "SELECT 1", "kind": kind}


def test_hero_views_bounds_and_kinds():
    _valid(
        "page_hero",
        {"title": "x", "views": [_view(k) for k in ("bars", "band", "gaps", "eeg", "arm")]},
    )
    _invalid("page_hero", {"title": "x", "views": []})
    _invalid("page_hero", {"title": "x", "views": [_view() for _ in range(7)]})
    _invalid("page_hero", {"title": "x", "views": [_view("pie")]})
    _invalid(
        "page_hero", {"title": "x", "views": [{"tab": "Ask", "question": "q", "kind": "bars"}]}
    )


def test_item_links_are_checked():
    items = [{"title": "HCI", "url": "/en/research/"}, {"title": "Robotics", "url": "javascript:x"}]
    _invalid("domains", {"items": items})
    items[1]["url"] = "https://example.org"
    _valid("domains", {"items": items})


def test_focus_areas_needs_two_items():
    _invalid("focus_areas", {"items": [{"title": "only one"}]})
    _valid("focus_areas", {"items": [{"title": "one"}, {"title": "two"}]})


def test_sections_without_required_fields_accept_empty_settings():
    for block_type in ("page_meta", "journey", "writing_list", "contact_links"):
        _valid(block_type, {})


def _stage(label="Space", period="2014 - 2018", title="Interior architecture", **extra):
    return {"label": label, "period": period, "title": title, **extra}


def test_journey_path_needs_two_stages_with_label_period_and_title():
    two = [_stage(), _stage("Image", "2018 - 2022", "Visual communication")]
    _valid("journey_path", {"stages": two})
    _invalid("journey_path", {"stages": [_stage()]})
    _invalid("journey_path", {"stages": [_stage(), {"label": "x", "period": "y"}]})
    _invalid("journey_path", {"stages": [_stage() for _ in range(9)]})


def test_journey_path_accepts_the_optional_story_fields():
    full = _stage(org="Sooreh University", body="What I did.", carries="What I took on.")
    stages = [full, _stage("Image", "2018", "Next")]
    story = {"heading": "My path", "lead": "Intro", "stages": stages, "closing": "So."}
    _valid("journey_path", story)
    _invalid("journey_path", {"stages": stages, "surprise": "x"})
