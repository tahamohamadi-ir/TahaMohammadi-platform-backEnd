"""The public story must follow the newest publication, not the newest date.

The admin composition editor dates a snapshot with "now"; a lesson publish
(admin or courses-repo sync) dates it with the story's first publication.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from apps.composition.models import CompositionPage
from apps.composition.projection import public_story_document
from apps.content.models import PublicationSnapshot


@pytest.mark.django_db
def test_later_publication_wins_over_an_earlier_one_with_a_newer_date():
    first_published = timezone.now() - timedelta(days=3)
    story = CompositionPage.objects.create(
        key="lesson-x-y-fa",
        kind="story",
        locale="fa",
        title="t",
        status="published",
        published_at=first_published,
    )

    def snapshot(text, published_at):
        PublicationSnapshot.objects.create(
            entity_key="composition",
            object_id=story.pk,
            locale="fa",
            slug=story.key,
            snapshot={
                "locale": "fa",
                "title": "t",
                "sections": [
                    {
                        "layout": "1col",
                        "blocks": [{"blockType": "lesson_text", "settings": {"lmd": text}}],
                    }
                ],
            },
            published_at=published_at,
        )

    snapshot("old text, published from the editor", first_published + timedelta(days=1))
    snapshot("new text, published by the sync", first_published)

    doc = public_story_document(story, "fa")

    assert doc["sections"][0]["blocks"][0]["settings"]["lmd"] == "new text, published by the sync"
