"""Reusable client wrapper around ``scripts.cms_bridge`` with typed helpers."""

from __future__ import annotations

import hashlib
import os
import urllib.parse
from pathlib import Path
from typing import Any

from scripts.cms_bridge import (
    ORIGIN,
    Bridge,
    BridgeError,
    run_plan,
)

SUPPORTED_ENTITIES: tuple[str, ...] = (
    "project",
    "publication",
    "book",
    "talk",
    "article",
    "research-topic",
    "research-statement",
    "download",
    "profile",
    "landing",
)


class CmsClient:
    """High-level CMS client supporting Bearer token or env-supplied session auth."""

    def __init__(
        self,
        *,
        origin: str | None = None,
        token: str | None = None,
        bridge: Bridge | None = None,
    ):
        resolved_origin = origin or os.environ.get("TAHA_CMS_ORIGIN", ORIGIN)
        resolved_token = token if token is not None else (os.environ.get("TAHA_CMS_TOKEN") or None)
        self.bridge = bridge or Bridge(origin=resolved_origin, token=resolved_token)
        self._logged_in = bool(self.bridge.token)

    def ensure_auth(self) -> None:
        if self._logged_in:
            return
        username = os.environ.get("TAHA_CMS_USERNAME", "")
        password = os.environ.get("TAHA_CMS_PASSWORD", "")
        otp = os.environ.get("TAHA_CMS_OTP", "")
        if not username or not password:
            raise BridgeError(
                "CMS authentication required: set TAHA_CMS_TOKEN (recommended) "
                "or TAHA_CMS_USERNAME/TAHA_CMS_PASSWORD[/TAHA_CMS_OTP]."
            )
        self.bridge.login(username, password, otp)
        self._logged_in = True

    def _get(self, path: str, params: dict[str, Any] | None = None):
        self.ensure_auth()
        if params:
            clean = {k: str(v) for k, v in params.items() if v is not None and v != ""}
            if clean:
                path = f"{path}?{urllib.parse.urlencode(clean)}"
        return self.bridge.request("GET", path)

    def _check_entity(self, entity: str) -> str:
        name = (entity or "").strip().lower()
        if name not in SUPPORTED_ENTITIES:
            raise BridgeError(
                f"Unsupported entity {entity!r}. Expected one of: {', '.join(SUPPORTED_ENTITIES)}."
            )
        return name

    def doctor(self) -> dict[str, Any]:
        return self.bridge.doctor()

    def get_schema(self) -> Any:
        return self._get("/content/schema")

    def list_content(
        self,
        entity: str,
        *,
        locale: str | None = None,
        status: str | None = None,
        q: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Any:
        name = self._check_entity(entity)
        return self._get(
            f"/content/{name}",
            {
                "locale": locale,
                "status": status,
                "q": q,
                "page": page,
                "pageSize": page_size,
            },
        )

    def get_content(self, entity: str, record_id: int) -> Any:
        name = self._check_entity(entity)
        return self._get(f"/content/{name}/{int(record_id)}")

    def list_pages(self, *, kind: str | None = None, locale: str | None = None) -> Any:
        return self._get("/composition", {"kind": kind, "locale": locale})

    def get_page(self, page_id: int) -> Any:
        return self._get(f"/composition/{int(page_id)}")

    def get_site_settings(self, locale: str | None = None) -> Any:
        if locale in ("fa", "en"):
            return self._get(f"/site/{locale}")
        return self._get("/site")

    def list_media(
        self,
        *,
        q: str | None = None,
        media_type: str | None = None,
        page: int = 1,
        page_size: int = 50,
    ) -> Any:
        return self._get(
            "/media",
            {"q": q, "type": media_type, "page": page, "pageSize": page_size},
        )

    def list_courses(self, *, locale: str | None = None) -> Any:
        return self._get("/content/course", {"locale": locale, "pageSize": 100})

    def list_roadmaps(self, *, locale: str | None = None) -> Any:
        return self._get("/learning/roadmaps", {"locale": locale})

    def publication_jobs(self, *, page: int = 1) -> Any:
        return self._get("/publication-jobs", {"page": page})

    def list_resumes(self) -> Any:
        return self._get("/resumes")

    def get_resume(self, variant: str, locale: str) -> Any:
        return self._get(f"/resumes/{variant}/{locale}")

    def update_resume(
        self,
        variant: str,
        locale: str,
        *,
        data: dict[str, Any],
        title: str | None = None,
        status: str | None = None,
        if_match: str | None = None,
    ) -> Any:
        self.ensure_auth()
        body: dict[str, Any] = {"data": data}
        if title is not None:
            body["title"] = title
        if status is not None:
            body["status"] = status
        return self.bridge.request(
            "PUT",
            f"/resumes/{variant}/{locale}",
            body=body,
            if_match=if_match,
            apply=True,
        )

    def create_draft(self, entity: str, body: dict[str, Any]) -> Any:
        name = self._check_entity(entity)
        self.ensure_auth()
        payload = {**body, "status": "draft"}
        return self.bridge.request("POST", f"/content/{name}", body=payload, apply=True)

    def update_draft(
        self,
        entity: str,
        record_id: int,
        body: dict[str, Any],
        if_match: str,
    ) -> Any:
        name = self._check_entity(entity)
        self.ensure_auth()
        return self.bridge.request(
            "PUT",
            f"/content/{name}/{int(record_id)}",
            body=body,
            if_match=if_match,
            apply=True,
        )

    def update_page_sections(
        self,
        page_id: int,
        *,
        sections: list[dict[str, Any]],
        if_match: str,
        title: str | None = None,
    ) -> Any:
        self.ensure_auth()
        body: dict[str, Any] = {"sections": sections, "status": "draft"}
        if title is not None:
            body["title"] = title
        return self.bridge.request(
            "PUT",
            f"/composition/{int(page_id)}",
            body=body,
            if_match=if_match,
            apply=True,
        )

    def update_site_settings(
        self,
        body: dict[str, Any],
        if_match: str,
        *,
        locale: str | None = None,
    ) -> Any:
        self.ensure_auth()
        path = f"/site/{locale}" if locale in ("fa", "en") else "/site"
        return self.bridge.request("PUT", path, body=body, if_match=if_match, apply=True)

    def upload_media(
        self,
        file_path: str,
        title: str,
        *,
        sha256: str | None = None,
        alt_text_fa: str | None = None,
        alt_text_en: str | None = None,
    ) -> Any:
        self.ensure_auth()
        path = Path(file_path)
        computed = sha256 or hashlib.sha256(path.read_bytes()).hexdigest()
        op: dict[str, Any] = {
            "method": "POST",
            "path": "/media",
            "file": str(path),
            "sha256": computed,
            "title": title,
        }
        if alt_text_fa:
            op["altTextFa"] = alt_text_fa
        if alt_text_en:
            op["altTextEn"] = alt_text_en
        return self.bridge.upload(op, apply=True)

    def validate_plan(self, plan: dict[str, Any]) -> dict[str, Any]:
        return run_plan(self.bridge, plan, apply=False)

    def apply_plan(self, plan: dict[str, Any], *, dry_run: bool = True) -> dict[str, Any]:
        if dry_run:
            return run_plan(self.bridge, plan, apply=False)
        self.ensure_auth()
        return run_plan(self.bridge, plan, apply=True)

    def transition_content(
        self,
        entity: str,
        record_id: int,
        *,
        target_status: str,
        if_match: str,
        reason: str = "",
        confirm: bool = False,
    ) -> Any:
        if not confirm:
            raise BridgeError("Lifecycle transition refused: pass confirm=True explicitly.")
        name = self._check_entity(entity)
        self.ensure_auth()
        body: dict[str, Any] = {"to": target_status}
        if reason:
            body["reason"] = reason
        return self.bridge.request(
            "POST",
            f"/content/{name}/{int(record_id)}/transition",
            body=body,
            if_match=if_match,
            apply=True,
        )

    def publish_page(
        self,
        page_id: int,
        *,
        if_match: str,
        confirm: bool = False,
    ) -> Any:
        if not confirm:
            raise BridgeError("Page publish refused: pass confirm=True explicitly.")
        self.ensure_auth()
        return self.bridge.request(
            "PUT",
            f"/composition/{int(page_id)}",
            body={"status": "published"},
            if_match=if_match,
            apply=True,
        )

    def publish_site_settings(
        self,
        locale: str,
        *,
        if_match: str,
        confirm: bool = False,
    ) -> Any:
        if not confirm:
            raise BridgeError("Site publish refused: pass confirm=True explicitly.")
        if locale not in ("fa", "en"):
            raise BridgeError("locale must be 'fa' or 'en'.")
        self.ensure_auth()
        return self.bridge.request(
            "POST",
            f"/site/{locale}/publish",
            body={},
            if_match=if_match,
            apply=True,
        )

    def access_catalog(
        self,
        *,
        type_filter: str | None = None,
        q: str | None = None,
    ) -> Any:
        self.ensure_auth()
        params: dict[str, Any] = {}
        if type_filter:
            params["type"] = type_filter
        if q:
            params["q"] = q
        return self.bridge.request("GET", "/access/catalog", query=params or None)

    def access_inspect_item(self, target_type: str, target_key: str) -> Any:
        self.ensure_auth()
        return self.bridge.request("GET", f"/access/items/{target_type}/{target_key}")

    def access_set_policy(
        self,
        target_type: str,
        target_key: str,
        *,
        access_mode: str,
        denied_visibility: str = "show_locked",
        preview_mode: str = "summary",
        preview_blocks: int = 2,
        note: str = "",
    ) -> Any:
        self.ensure_auth()
        return self.bridge.request(
            "POST",
            "/access/policies",
            body={
                "targetType": target_type,
                "targetKey": target_key,
                "accessMode": access_mode,
                "deniedVisibility": denied_visibility,
                "previewMode": preview_mode,
                "previewBlocks": int(preview_blocks),
                "note": note,
            },
            apply=True,
        )

    def access_bulk_policy(
        self,
        targets: list[dict[str, str]],
        *,
        access_mode: str,
        denied_visibility: str = "show_locked",
        preview_mode: str = "summary",
        preview_blocks: int = 2,
        note: str = "",
    ) -> Any:
        self.ensure_auth()
        return self.bridge.request(
            "POST",
            "/access/bulk-policy",
            body={
                "targets": targets,
                "accessMode": access_mode,
                "deniedVisibility": denied_visibility,
                "previewMode": preview_mode,
                "previewBlocks": int(preview_blocks),
                "note": note,
            },
            apply=True,
        )

    def access_bulk_entitlements(
        self,
        *,
        action: str,
        targets: list[dict[str, str]],
        effect: str = "allow",
        account_ids: list[int] | None = None,
        group_ids: list[int] | None = None,
        reason: str = "",
    ) -> Any:
        self.ensure_auth()
        return self.bridge.request(
            "POST",
            "/access/bulk-entitlements",
            body={
                "action": action,
                "effect": effect,
                "targets": targets,
                "accountIds": account_ids or [],
                "groupIds": group_ids or [],
                "reason": reason,
            },
            apply=True,
        )
