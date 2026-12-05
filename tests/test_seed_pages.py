"""seed_pages: starter pages are created as drafts, idempotently, and always valid."""

import io

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.composition.models import CompositionPage
from apps.content.models import LifecycleStatus, Project


def _run(*args):
    out = io.StringIO()
    call_command("seed_pages", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
def test_creates_six_draft_pages():
    assert "6 created" in _run()
    pages = CompositionPage.objects.filter(kind="page")
    assert pages.count() == 6
    assert set(pages.values_list("status", flat=True)) == {"draft"}
    assert set(pages.values_list("key", flat=True)) >= {
        "page-home-en",
        "page-home-fa",
        "page-contact-en",
    }


@pytest.mark.django_db
def test_second_run_changes_nothing():
    _run()
    page = CompositionPage.objects.get(key="page-home-en")
    title = page.sections.first().blocks.first().settings.get("seoTitle")
    block = page.sections.first().blocks.first()
    block.settings = {**block.settings, "seoTitle": "Edited by the owner"}
    block.save()
    assert "6 kept" in _run()
    block.refresh_from_db()
    assert block.settings["seoTitle"] == "Edited by the owner" and title != "Edited by the owner"


@pytest.mark.django_db
def test_dry_run_saves_nothing():
    assert "dry run" in _run("--dry-run")
    assert CompositionPage.objects.count() == 0


@pytest.mark.django_db
def test_missing_records_drop_the_section_instead_of_failing():
    _run()
    types = [
        s.blocks.first().block_type
        for s in CompositionPage.objects.get(key="page-home-en").sections.all()
    ]
    assert "featured_work" not in types
    assert types[:2] == ["page_meta", "page_hero"]


@pytest.mark.django_db
def test_existing_projects_become_featured_records():
    live = Project.objects.create(
        locale="en",
        slug="pars-sql-vtd-edge",
        title="PARS-SQL",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    _run()
    page = CompositionPage.objects.get(key="page-home-en")
    work = next(
        b for s in page.sections.all() for b in s.blocks.all() if b.block_type == "featured_work"
    )
    assert work.settings["records"] == [{"family": "project", "id": str(live.pk)}]


@pytest.mark.django_db
def test_force_replaces_sections_and_resets_to_draft():
    _run()
    page = CompositionPage.objects.get(key="page-about-en")
    page.sections.first().delete()
    page.status = "published"
    page.save()
    assert "6 replaced" in _run("--force")
    page.refresh_from_db()
    assert page.status == "draft" and page.sections.count() == 3
