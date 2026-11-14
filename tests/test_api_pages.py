"""Public pages API: published kind="page" compositions as ordered sections."""

import pytest
from django.test import Client
from django.utils import timezone

from apps.composition.models import CompositionBlock, CompositionPage, CompositionSection
from apps.content.models import LifecycleStatus, Project, PublicationSnapshot


@pytest.fixture
def api_client():
    return Client()


def _page(slug="home", locale="en", status="published", blocks=()):
    page = CompositionPage.objects.create(
        key=f"page-{slug}-{locale}",
        kind="page",
        locale=locale,
        title="Home",
        status=status,
        published_at=timezone.now() if status == "published" else None,
    )
    for position, (block_type, settings, enabled) in enumerate(blocks):
        section = CompositionSection.objects.create(
            page=page, position=position, layout="1col", enabled=enabled
        )
        CompositionBlock.objects.create(
            section=section, position=0, block_type=block_type, settings=settings
        )
    return page


HERO = ("page_hero", {"title": "From a question to an answer"}, True)
QUOTE = ("pull_quote", {"body": "Plain words."}, True)


@pytest.mark.django_db
def test_published_page_returns_sections_in_order(api_client):
    _page(blocks=[HERO, QUOTE])
    res = api_client.get("/api/v1/pages/en/home")
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"slug", "locale", "title", "updatedAt", "meta", "sections"}
    assert body["slug"] == "home"
    assert body["locale"] == "en"
    assert [section["type"] for section in body["sections"]] == ["page_hero", "pull_quote"]
    assert body["sections"][0]["settings"]["title"] == "From a question to an answer"


@pytest.mark.django_db
def test_draft_page_is_not_found(api_client):
    _page(status="draft", blocks=[HERO])
    assert api_client.get("/api/v1/pages/en/home").status_code == 404
    assert api_client.get("/api/v1/pages/en").json() == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/pages/fa/home",
        "/api/v1/pages/de/home",
        "/api/v1/pages/en/Home!",
        "/api/v1/pages/en/missing",
    ],
)
def test_wrong_locale_or_slug_is_not_found(api_client, path):
    _page(blocks=[HERO])
    assert api_client.get(path).status_code == 404


@pytest.mark.django_db
def test_disabled_section_is_left_out(api_client):
    _page(blocks=[HERO, ("pull_quote", {"body": "hidden"}, False)])
    sections = api_client.get("/api/v1/pages/en/home").json()["sections"]
    assert [section["type"] for section in sections] == ["page_hero"]


@pytest.mark.django_db
def test_page_meta_is_lifted_out_of_sections(api_client):
    _page(blocks=[("page_meta", {"seoTitle": "Taha", "seoDescription": "About"}, True), HERO])
    body = api_client.get("/api/v1/pages/en/home").json()
    assert body["meta"] == {"seoTitle": "Taha", "seoDescription": "About", "socialImage": None}
    assert [section["type"] for section in body["sections"]] == ["page_hero"]


@pytest.mark.django_db
def test_edits_after_publishing_stay_private_until_republished(api_client):
    page = _page(blocks=[HERO])
    PublicationSnapshot.objects.create(
        entity_key="composition",
        object_id=page.pk,
        locale="en",
        slug=page.key,
        published_at=timezone.now(),
        snapshot={
            "locale": "en",
            "title": "Home",
            "sections": [
                {
                    "layout": "1col",
                    "ratio": "",
                    "enabled": True,
                    "blocks": [
                        {
                            "blockType": "page_hero",
                            "settings": {"title": "Published"},
                            "enabled": True,
                        }
                    ],
                }
            ],
        },
    )
    block = CompositionBlock.objects.get(section__page=page)
    block.settings = {"title": "Unpublished edit"}
    block.save()
    page.status = "draft"
    page.save()
    body = api_client.get("/api/v1/pages/en/home").json()
    assert body["sections"][0]["settings"]["title"] == "Published"


@pytest.mark.django_db
def test_only_published_records_are_projected(api_client):
    live = Project.objects.create(
        locale="en",
        slug="live",
        title="Live",
        status=LifecycleStatus.PUBLISHED,
        published_at=timezone.now(),
    )
    draft = Project.objects.create(
        locale="en", slug="draft", title="Draft", status=LifecycleStatus.DRAFT
    )
    records = [
        {"family": "project", "id": str(live.pk)},
        {"family": "project", "id": str(draft.pk)},
    ]
    _page(blocks=[HERO, ("featured_work", {"records": records}, True)])
    projected = api_client.get("/api/v1/pages/en/home").json()["sections"][1]["settings"]["records"]
    assert [record["id"] for record in projected] == [str(live.pk)]
    assert projected[0]["title"] == "Live" and projected[0]["slug"] == "live"


@pytest.mark.django_db
def test_list_returns_published_pages_of_the_locale(api_client):
    _page(slug="home", blocks=[HERO])
    _page(slug="about", blocks=[HERO])
    _page(slug="home", locale="fa", blocks=[HERO])
    _page(slug="now", status="draft", blocks=[HERO])
    assert [item["slug"] for item in api_client.get("/api/v1/pages/en").json()] == ["about", "home"]
    assert api_client.get("/api/v1/pages/de").status_code == 404
