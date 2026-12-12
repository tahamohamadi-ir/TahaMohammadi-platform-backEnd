"""Learning roadmaps (ROADMAP-V1): parser fixtures, repo sync, public and admin API."""

from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from pathlib import Path

import pytest
from django.test import Client
from django.utils import timezone

from apps.content.models import Chapter, Course, Lesson, Roadmap
from apps.content.roadmap_doc import parse
from tests.test_admin_content_write import (  # noqa: F401 - shared fixtures
    admin_api_client,
    csrf_client,
    totp_device,
)

HERE = Path(__file__).parent
FIX = HERE / "fixtures" / "roadmap-v1"
CONTRACT = HERE.parents[1] / "Docs" / "03-contracts" / "fixtures" / "roadmap-v1"
TOKEN = "r" * 40
URL = "/api/learning/roadmap-sync"

ROADMAP = """\
roadmap: 1
slug: maths-for-ai
kind: subject
domain: math
fa:
  title: ریاضی برای هوش مصنوعی
  summary: خلاصه
en:
  title: Maths for AI
  summary: Summary
stages:
  - id: base
    fa: { title: پایه }
    en: { title: Base }
    nodes:
      - id: calc
        fa: { label: حسابان }
        en: { label: Calculus }
        links:
          - course: calculus
      - id: limits
        importance: optional
        requires: [calc]
        fa: { label: حد }
        en: { label: Limits }
        links:
          - lesson: calculus/limits
          - lesson: calculus/hidden
      - id: chapter-one
        fa: { label: فصل یک }
        en: { label: Chapter one }
        links:
          - chapter: calculus/ch1
      - id: later
        fa: { label: بعداً }
        en: { label: Later }
        links:
          - course: deep-learning
        resources:
          - url: https://example.org/dl
            kind: book
            lang: en
            free: true
            title: A book
"""


@pytest.fixture(autouse=True)
def _token(settings):
    settings.LEARNING_SYNC_TOKEN = TOKEN


@pytest.fixture
def builds(monkeypatch):
    calls: list[str] = []
    monkeypatch.setattr("apps.rebuild.github_dispatch.request_site_build_on_commit", calls.append)
    return calls


@pytest.fixture
def content(db):
    past = timezone.now() - timedelta(days=1)
    for locale, title in (("en", "Calculus"), ("fa", "حسابان")):
        course = Course.objects.create(
            locale=locale, slug="calculus", title=title, status="published", published_at=past
        )
        ch = Chapter.objects.create(course=course, slug="ch1", position=1, title=f"{title} 1")
        Lesson.objects.create(
            course=course,
            chapter=ch,
            locale=locale,
            slug="limits",
            title=f"{title} limits",
            status="published",
            published_at=past,
            position=0,
        )
        Lesson.objects.create(
            course=course, chapter=ch, locale=locale, slug="hidden", title="draft", position=1
        )


def _sync(client: Client, text: str = ROADMAP, slug: str = "maths-for-ai", **query):
    params = "&".join(f"{k}={v}" for k, v in {"slug": slug, **query}.items())
    return client.post(
        f"{URL}?{params}",
        data=text.encode("utf-8"),
        content_type="text/plain; charset=utf-8",
        HTTP_AUTHORIZATION=f"Bearer {TOKEN}",
    )


def _publish(slug: str = "maths-for-ai") -> None:
    Roadmap.objects.filter(slug=slug).update(
        status="published", published_at=timezone.now() - timedelta(minutes=1)
    )


# --- parser ------------------------------------------------------------------


def test_fixtures_match_the_contract_copy():
    # Standalone CI does not check out the sibling coordination repository.
    # This manifest pins the canonical contract corpus in either checkout.
    manifest = HERE / "fixtures" / "roadmap-v1.sha256"
    expected = dict(
        (name, digest)
        for digest, name in (line.split("  ", 1) for line in manifest.read_text().splitlines())
    )
    actual = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in FIX.iterdir()}
    assert actual == expected
    if CONTRACT.is_dir():
        canonical = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in CONTRACT.iterdir()
        }
        assert canonical == expected


def test_every_fixture_gives_its_codes():
    expected = json.loads((FIX / "expected.json").read_text(encoding="utf-8"))
    for name, codes in expected.items():
        doc, errors, _ = parse((FIX / name).read_text(encoding="utf-8"), name[:-5])
        assert sorted({e["code"] for e in errors}) == sorted(codes), name
        assert (doc is None) == bool(codes), name


def test_parser_is_the_same_file_as_the_courses_repo_copy():
    repo = HERE.parents[2] / "courses-roadmaps" / "scripts" / "roadmap_doc.py"
    if not repo.exists():
        pytest.skip("courses repo checkout not next to this repository")
    module = HERE.parent / "apps" / "content" / "roadmap_doc.py"
    assert module.read_bytes() == repo.read_bytes()


# --- sync --------------------------------------------------------------------


def test_sync_needs_the_token(db):
    response = Client().post(f"{URL}?slug=x", data=b"", content_type="text/plain")
    assert response.status_code == 403


def test_bad_file_is_422_and_writes_nothing(db):
    response = _sync(Client(), ROADMAP.replace("kind: subject", "kind: job"))
    assert response.status_code == 422
    assert response.json()["errors"][0]["code"] == "RM_FIELD"
    assert not Roadmap.objects.exists()


def test_slug_must_match(db):
    response = _sync(Client(), slug="other")
    assert response.status_code == 422


def test_new_roadmap_is_a_draft_with_link_warnings(content, builds):
    response = _sync(Client(), source="repo:roadmaps/maths-for-ai.yaml")
    body = response.json()
    assert response.status_code == 200, body
    assert body["action"] == "create"
    row = Roadmap.objects.get(slug="maths-for-ai")
    assert row.status == "draft"
    assert row.version == 1
    assert row.source == "repo:roadmaps/maths-for-ai.yaml"
    assert [w["code"] for w in row.link_report] == ["RM_LINK_UNKNOWN"]  # deep-learning
    assert builds == []


def test_dry_run_and_unchanged(content, builds):
    assert _sync(Client(), dryRun=1).json()["action"] == "create"
    assert not Roadmap.objects.exists()
    _sync(Client())
    assert _sync(Client()).json()["action"] == "unchanged"
    assert Roadmap.objects.get().version == 1


def test_update_of_published_roadmap_stays_published_and_rebuilds(content, builds):
    _sync(Client())
    _publish()
    body = _sync(Client(), ROADMAP.replace("summary: Summary", "summary: New")).json()
    assert body["action"] == "update"
    row = Roadmap.objects.get()
    assert row.version == 2
    assert row.status == "published"
    assert row.text("en")["summary"] == "New"
    assert builds and "maths-for-ai" in builds[0]


# --- public API ----------------------------------------------------------------


def test_draft_roadmap_is_not_public(content, builds):
    _sync(Client())
    assert Client().get("/api/roadmaps/en").json() == []
    assert Client().get("/api/roadmaps/en/maths-for-ai").status_code == 404


def test_public_detail_resolves_links(content, builds, django_assert_max_num_queries):
    _sync(Client())
    _publish()
    with django_assert_max_num_queries(6):
        body = Client().get("/api/roadmaps/en/maths-for-ai").json()
    nodes = {n["id"]: n for n in body["stages"][0]["nodes"]}
    calc = nodes["calc"]["links"][0]
    assert calc["href"] == "/en/education/calculus/"
    assert calc["title"] == "Calculus"
    assert calc["lessonKeys"] == ["calculus/limits"]
    assert nodes["calc"]["contentState"] == "on-site"
    limits = nodes["limits"]["links"]
    assert limits[0]["href"] == "/en/education/calculus/lessons/limits/"
    assert limits[1]["href"] is None and limits[1]["published"] is False
    assert nodes["limits"]["contentState"] == "partial"
    assert nodes["chapter-one"]["links"][0]["href"] == "/en/education/calculus/#ch-ch1"
    assert nodes["later"]["contentState"] == "external"
    assert body["nodeCount"] == 4
    assert body["onSiteCount"] == 3
    assert body["alternateAvailable"] is True


def test_persian_projection_uses_persian_text(content, builds):
    _sync(Client())
    _publish()
    body = Client().get("/api/roadmaps/fa/maths-for-ai").json()
    assert body["title"] == "ریاضی برای هوش مصنوعی"
    assert body["stages"][0]["nodes"][0]["links"][0]["href"] == "/fa/education/calculus/"


def test_list_and_locale_filter(content, builds):
    _sync(
        Client(),
        ROADMAP.replace("domain: math\n", "domain: math\nlocales: [fa]\n")
        .replace("en:\n  title: Maths for AI\n  summary: Summary\n", "")
        .replace("    en: { title: Base }\n", "")
        .replace("        en: {", "        #en: {"),
    )
    _publish()
    assert [r["slug"] for r in Client().get("/api/roadmaps/fa").json()] == ["maths-for-ai"]
    assert Client().get("/api/roadmaps/en").json() == []
    assert Client().get("/api/roadmaps/xx").status_code == 404


def test_roadmap_link_collects_core_lessons(content, builds):
    _sync(Client())
    _publish()
    role = ROADMAP.replace("slug: maths-for-ai", "slug: ml-engineer").replace(
        "kind: subject", "kind: role"
    )
    role = role.split("      - id: limits")[0].replace(
        "- course: calculus", "- roadmap: maths-for-ai"
    )
    assert _sync(Client(), role, slug="ml-engineer").status_code == 200
    _publish("ml-engineer")
    node = Client().get("/api/roadmaps/en/ml-engineer").json()["stages"][0]["nodes"][0]
    link = node["links"][0]
    assert link["href"] == "/en/roadmaps/maths-for-ai/"
    assert link["title"] == "Maths for AI"
    assert link["lessonKeys"] == ["calculus/limits"]


# --- admin API -----------------------------------------------------------------


def test_admin_list_preview_and_publish(admin_api_client, content, builds):  # noqa: F811
    _sync(Client())
    rows = admin_api_client.get("/api/v1/admin/learning/roadmaps").json()
    assert rows[0]["slug"] == "maths-for-ai"
    assert rows[0]["status"] == "draft"
    assert rows[0]["warningCount"] == 1
    detail = admin_api_client.get("/api/v1/admin/learning/roadmaps/maths-for-ai").json()
    assert set(detail["preview"]) == {"fa", "en"}
    assert detail["linkReport"][0]["code"] == "RM_LINK_UNKNOWN"

    response = admin_api_client.post("/api/v1/admin/learning/roadmaps/maths-for-ai/publish")
    assert response.status_code == 200, response.content
    assert response.json()["status"] == "published"
    assert Client().get("/api/roadmaps/en/maths-for-ai").status_code == 200
    assert builds

    admin_api_client.post("/api/v1/admin/learning/roadmaps/maths-for-ai/unpublish")
    assert Client().get("/api/roadmaps/en/maths-for-ai").status_code == 404


def test_admin_needs_login(db):
    assert Client().get("/api/v1/admin/learning/roadmaps").status_code in (401, 403)


def test_admin_unknown_roadmap_is_404(admin_api_client):  # noqa: F811
    assert admin_api_client.get("/api/v1/admin/learning/roadmaps/nope").status_code == 404
