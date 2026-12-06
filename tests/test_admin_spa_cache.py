"""Hashed admin assets are cacheable; the SPA shell is never cached."""

from __future__ import annotations

import pytest
from django.test import Client

from apps.api import admin_spa

pytestmark = pytest.mark.django_db


@pytest.fixture
def spa_root(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("<!doctype html>")
    (tmp_path / "favicon.svg").write_text("<svg/>")
    monkeypatch.setattr(admin_spa, "SPA_ROOT", tmp_path)
    return tmp_path


def _cc(path: str) -> str:
    response = Client().get(path)
    assert response.status_code == 200
    return response["Cache-Control"]


def test_hashed_asset_is_immutable(spa_root):
    assert _cc("/admin/assets/index-abc123.js") == "public, max-age=31536000, immutable"


def test_shell_and_root_files_are_not_cached(spa_root):
    assert _cc("/admin/") == "no-store"
    assert _cc("/admin/favicon.svg") == "no-store"


def test_missing_asset_falls_back_uncached(spa_root):
    assert _cc("/admin/assets/gone.js") == "no-store"
