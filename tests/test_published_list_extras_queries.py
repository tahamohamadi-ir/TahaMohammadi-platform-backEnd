"""published_list_extras must not issue per-record queries (N+1 regression)."""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.content.models import Article, LifecycleStatus, PublicationSnapshot
from apps.content.published import published_list_extras

pytestmark = pytest.mark.django_db


def _draft_with_snapshots(n: int, *, archived: int = 0, tag: str = "a") -> list[Article]:
    rows = []
    for i in range(n):
        art = Article.objects.create(
            locale="fa",
            slug=f"extra-{tag}-{i}",
            title=f"live {i}",
            status=LifecycleStatus.ARCHIVED if i < archived else LifecycleStatus.DRAFT,
        )
        for version in ("old", "new"):
            PublicationSnapshot.objects.create(
                entity_key="article",
                object_id=art.pk,
                locale="fa",
                slug=art.slug,
                snapshot={"title": f"{version} {i}", "slug": art.slug},
            )
        rows.append(art)
    return rows


def test_query_count_is_constant_and_newest_snapshot_wins():
    rows = _draft_with_snapshots(3)
    with CaptureQueriesContext(connection) as small:
        extras = published_list_extras(Article, "article", "fa", set())
    assert {e.pk for e in extras} == {r.pk for r in rows}
    assert all(e.title.startswith("new ") for e in extras)

    _draft_with_snapshots(20, tag="b")
    with CaptureQueriesContext(connection) as large:
        extras = published_list_extras(Article, "article", "fa", set())
    assert len(extras) == 23
    assert len(large) == len(small) <= 3


def test_excluded_and_archived_rows_are_skipped():
    rows = _draft_with_snapshots(3, archived=1)
    extras = published_list_extras(Article, "article", "fa", {rows[2].pk})
    assert [e.pk for e in extras] == [rows[1].pk]
