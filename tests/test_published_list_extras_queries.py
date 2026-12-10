"""published_list_extras must not issue per-record queries (N+1 regression)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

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


def test_live_public_rows_are_not_loaded_as_extras():
    """A row that is public right now is its own published document.

    Lesson reads exclude only the siblings of one course, so every read used to
    load the full snapshot of every lesson in all other courses and drop them.
    """
    drafts = _draft_with_snapshots(2)
    live = _draft_with_snapshots(5, tag="live")
    Article.objects.filter(pk__in=[a.pk for a in live]).update(
        status=LifecycleStatus.PUBLISHED, published_at=timezone.now()
    )
    extras = published_list_extras(Article, "article", "fa", set())
    assert {e.pk for e in extras} == {a.pk for a in drafts}


def test_scheduled_and_relocated_rows_keep_their_published_snapshot():
    """Published status alone is not public: a future date, or a live row now in
    another locale, still falls back to the snapshot of this locale."""
    scheduled, relocated = _draft_with_snapshots(2)
    Article.objects.filter(pk=scheduled.pk).update(
        status=LifecycleStatus.PUBLISHED, published_at=timezone.now() + timedelta(days=1)
    )
    Article.objects.filter(pk=relocated.pk).update(
        status=LifecycleStatus.PUBLISHED, published_at=timezone.now(), locale="en"
    )
    extras = published_list_extras(Article, "article", "fa", set())
    assert {e.pk for e in extras} == {scheduled.pk, relocated.pk}
