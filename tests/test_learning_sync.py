"""Anonymous learning progress sync (Learning v2 P6-06)."""

from __future__ import annotations

import datetime
import json

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from apps.api.public_learning_sync import ALPHABET, normalize_code
from apps.content.models import LearningSync

URL = "/api/learning/sync"
PROGRESS = {"v": 2, "lessons": {"ela/linear-systems": {"seen": [0], "done": True}}}


@pytest.fixture(autouse=True)
def _clear_cache():
    cache.clear()
    yield
    cache.clear()


def post(client, body, **extra):
    return client.post(URL, json.dumps(body), content_type="application/json", **extra)


def put(client, code, body):
    return client.put(f"{URL}/{code}", json.dumps(body), content_type="application/json")


def test_create_read_write_delete(db, client):
    r = post(client, {"data": PROGRESS})
    assert r.status_code == 201
    assert r["Cache-Control"] == "no-store"
    code, rev = r.json()["code"], r.json()["rev"]
    assert len(code) == 12 and set(code) <= set(ALPHABET) and rev == 1

    # Codes are typed by people: dashes, spaces, lower case and Persian digits work.
    pretty = f"{code[:4]}-{code[4:8]} {code[8:]}".lower().translate(
        str.maketrans("23456789", "۲۳۴۵۶۷۸۹")
    )
    r = client.get(f"{URL}/{pretty}")
    assert r.status_code == 200 and r.json()["data"] == PROGRESS

    newer = {**PROGRESS, "prefs": {"mode": "full"}}
    r = put(client, code, {"data": newer, "rev": 1})
    assert r.status_code == 200 and r.json()["rev"] == 2

    # A stale revision gets the stored copy back to merge, and nothing changes.
    r = put(client, code, {"data": PROGRESS, "rev": 1})
    assert r.status_code == 409
    assert r.json() == {"code": code, "rev": 2, "data": newer}

    assert client.delete(f"{URL}/{code}").status_code == 204
    assert client.get(f"{URL}/{code}").status_code == 404


def test_rejects_bad_input(db, client):
    assert post(client, {"data": {"lessons": {}}}).status_code == 422
    assert post(client, {"data": [1]}).status_code == 422
    big = {"v": 2, "pad": "x" * (64 * 1024)}
    assert post(client, {"data": big}).status_code == 413
    assert post(client, {"data": PROGRESS}, HTTP_ORIGIN="https://evil.example").status_code == 403
    assert client.get(f"{URL}/not-a-code").status_code == 404
    assert client.get(f"{URL}/{'2' * 12}").status_code == 404
    assert normalize_code("abcd-efgh-jkmn") == "ABCDEFGHJKMN"
    assert normalize_code("ABCDEFGHIJKL") is None  # I and L are not in the alphabet
    assert not LearningSync.objects.exists()


def test_rate_limits_creates(db, client):
    codes = [post(client, {"data": PROGRESS}).status_code for _ in range(11)]
    assert codes[:10] == [201] * 10 and codes[10] == 429


def test_unused_codes_expire(db, client):
    old = LearningSync.objects.create(
        code="A" * 12, data=PROGRESS, used_at=timezone.now() - datetime.timedelta(days=181)
    )
    kept = LearningSync.objects.create(
        code="B" * 12, data=PROGRESS, used_at=timezone.now() - datetime.timedelta(days=179)
    )
    post(client, {"data": PROGRESS})  # a create prunes on the way
    assert not LearningSync.objects.filter(pk=old.pk).exists()
    assert LearningSync.objects.filter(pk=kept.pk).exists()
    kept.used_at = timezone.now() - datetime.timedelta(days=200)
    kept.save()
    call_command("prune_learning_sync")
    assert not LearningSync.objects.filter(pk=kept.pk).exists()


def test_read_refreshes_last_use(db, client):
    row = LearningSync.objects.create(
        code="C" * 12, data=PROGRESS, used_at=timezone.now() - datetime.timedelta(days=100)
    )
    client.get(f"{URL}/{row.code}")
    row.refresh_from_db()
    assert timezone.now() - row.used_at < datetime.timedelta(minutes=1)
