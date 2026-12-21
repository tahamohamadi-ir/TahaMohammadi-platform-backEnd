"""Zero-dependency JSON-RPC 2.0 MCP stdio server for ``tahamohamadi.ir`` CMS.

Works identically across Antigravity, Claude Code, Codex CLI, OpenCode, and any
standard MCP client over stdin/stdout without requiring extra packages.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any

from scripts.cms_bridge import BridgeError
from tools.taha_cms_mcp.client import CmsClient

SERVER_NAME = "taha-cms"
SERVER_VERSION = "1.0.0"
PROTOCOL_VERSION = "2024-11-05"


def _obj_schema(
    properties: dict[str, Any],
    required: list[str] | None = None,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


TOOLS: list[dict[str, Any]] = [
    {
        "name": "cms_doctor",
        "description": "Check CMS health, auth status, and public project endpoints.",
        "inputSchema": _obj_schema({}),
    },
    {
        "name": "cms_get_schema",
        "description": "Fetch the deployed writable content schema from the CMS.",
        "inputSchema": _obj_schema({}),
    },
    {
        "name": "cms_list_content",
        "description": (
            "List CMS records for an entity (project, publication, book, talk, article, etc.)."
        ),
        "inputSchema": _obj_schema(
            {
                "entity": {"type": "string"},
                "locale": {"type": "string", "enum": ["fa", "en"]},
                "status": {"type": "string"},
                "q": {"type": "string"},
                "page": {"type": "integer", "minimum": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 100},
            },
            ["entity"],
        ),
    },
    {
        "name": "cms_get_content",
        "description": (
            "Fetch one CMS record by entity and numeric ID (includes updatedAt for If-Match)."
        ),
        "inputSchema": _obj_schema(
            {"entity": {"type": "string"}, "id": {"type": "integer", "minimum": 1}},
            ["entity", "id"],
        ),
    },
    {
        "name": "cms_list_pages",
        "description": "List composition pages (home, about, contact, custom stories).",
        "inputSchema": _obj_schema(
            {
                "kind": {"type": "string"},
                "locale": {"type": "string", "enum": ["fa", "en"]},
            }
        ),
    },
    {
        "name": "cms_get_page",
        "description": "Fetch one composition page with full sections and updatedAt.",
        "inputSchema": _obj_schema({"pageId": {"type": "integer", "minimum": 1}}, ["pageId"]),
    },
    {
        "name": "cms_get_site_settings",
        "description": (
            "Read global or localized (fa/en) site settings, contact info, and downloads."
        ),
        "inputSchema": _obj_schema({"locale": {"type": "string", "enum": ["fa", "en"]}}),
    },
    {
        "name": "cms_list_media",
        "description": "List media library items (images, PDFs).",
        "inputSchema": _obj_schema(
            {
                "q": {"type": "string"},
                "type": {"type": "string", "enum": ["image", "pdf", "video", "audio"]},
                "page": {"type": "integer", "minimum": 1},
                "pageSize": {"type": "integer", "minimum": 1, "maximum": 100},
            }
        ),
    },
    {
        "name": "cms_list_courses",
        "description": "List CMS courses.",
        "inputSchema": _obj_schema({"locale": {"type": "string", "enum": ["fa", "en"]}}),
    },
    {
        "name": "cms_list_roadmaps",
        "description": "List CMS learning roadmaps.",
        "inputSchema": _obj_schema({"locale": {"type": "string", "enum": ["fa", "en"]}}),
    },
    {
        "name": "cms_publication_jobs",
        "description": "List recent static-site publication/rebuild jobs.",
        "inputSchema": _obj_schema({"page": {"type": "integer", "minimum": 1}}),
    },
    {
        "name": "cms_list_resumes",
        "description": "List structured ResumeDocument records (academic/industry, fa/en).",
        "inputSchema": _obj_schema({}),
    },
    {
        "name": "cms_get_resume",
        "description": "Fetch one structured ResumeDocument by variant and locale.",
        "inputSchema": _obj_schema(
            {
                "variant": {"type": "string", "enum": ["academic", "industry"]},
                "locale": {"type": "string", "enum": ["fa", "en"]},
            },
            ["variant", "locale"],
        ),
    },
    {
        "name": "cms_update_resume",
        "description": "Create or update a structured ResumeDocument (pass ifMatch when updating).",
        "inputSchema": _obj_schema(
            {
                "variant": {"type": "string", "enum": ["academic", "industry"]},
                "locale": {"type": "string", "enum": ["fa", "en"]},
                "title": {"type": "string"},
                "data": {"type": "object"},
                "status": {"type": "string", "enum": ["draft", "review", "published", "archived"]},
                "ifMatch": {"type": "string"},
            },
            ["variant", "locale", "data"],
        ),
    },
    {
        "name": "cms_create_draft",
        "description": "Create a new CMS record strictly in draft status.",
        "inputSchema": _obj_schema(
            {"entity": {"type": "string"}, "body": {"type": "object"}},
            ["entity", "body"],
        ),
    },
    {
        "name": "cms_update_draft",
        "description": "Update an existing CMS record with optimistic locking (ifMatch required).",
        "inputSchema": _obj_schema(
            {
                "entity": {"type": "string"},
                "id": {"type": "integer", "minimum": 1},
                "body": {"type": "object"},
                "ifMatch": {"type": "string"},
            },
            ["entity", "id", "body", "ifMatch"],
        ),
    },
    {
        "name": "cms_update_page_sections",
        "description": "Save composition page sections as draft (ifMatch required).",
        "inputSchema": _obj_schema(
            {
                "pageId": {"type": "integer", "minimum": 1},
                "sections": {"type": "array", "items": {"type": "object"}},
                "ifMatch": {"type": "string"},
                "title": {"type": "string"},
            },
            ["pageId", "sections", "ifMatch"],
        ),
    },
    {
        "name": "cms_update_site_settings",
        "description": "Update global or localized site settings with ifMatch.",
        "inputSchema": _obj_schema(
            {
                "body": {"type": "object"},
                "ifMatch": {"type": "string"},
                "locale": {"type": "string", "enum": ["fa", "en"]},
            },
            ["body", "ifMatch"],
        ),
    },
    {
        "name": "cms_upload_media",
        "description": (
            "Upload a PDF (<=20MB) or WebP/PNG/JPEG image (<=5MB) with SHA-256 verification."
        ),
        "inputSchema": _obj_schema(
            {
                "filePath": {"type": "string"},
                "title": {"type": "string"},
                "sha256": {"type": "string"},
                "altTextFa": {"type": "string"},
                "altTextEn": {"type": "string"},
            },
            ["filePath", "title"],
        ),
    },
    {
        "name": "cms_validate_plan",
        "description": "Validate a CMS mutation plan offline (zero network requests).",
        "inputSchema": _obj_schema({"plan": {"type": "object"}}, ["plan"]),
    },
    {
        "name": "cms_apply_plan",
        "description": "Apply a reviewed CMS plan (defaults to dryRun=true for safety).",
        "inputSchema": _obj_schema(
            {"plan": {"type": "object"}, "dryRun": {"type": "boolean"}},
            ["plan"],
        ),
    },
    {
        "name": "cms_transition_content",
        "description": (
            "Publish/review/archive a content record (requires publish scope and confirm=true)."
        ),
        "inputSchema": _obj_schema(
            {
                "entity": {"type": "string"},
                "id": {"type": "integer", "minimum": 1},
                "targetStatus": {
                    "type": "string",
                    "enum": ["draft", "review", "scheduled", "published", "archived"],
                },
                "ifMatch": {"type": "string"},
                "reason": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            ["entity", "id", "targetStatus", "ifMatch", "confirm"],
        ),
    },
    {
        "name": "cms_publish_page",
        "description": "Publish a composition page (requires publish scope and confirm=true).",
        "inputSchema": _obj_schema(
            {
                "pageId": {"type": "integer", "minimum": 1},
                "ifMatch": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            ["pageId", "ifMatch", "confirm"],
        ),
    },
    {
        "name": "cms_publish_site_settings",
        "description": "Publish localized site settings (requires publish scope and confirm=true).",
        "inputSchema": _obj_schema(
            {
                "locale": {"type": "string", "enum": ["fa", "en"]},
                "ifMatch": {"type": "string"},
                "confirm": {"type": "boolean"},
            },
            ["locale", "ifMatch", "confirm"],
        ),
    },
    {
        "name": "cms_access_catalog",
        "description": "List unified ADR-0014 content access catalog with effective policies.",
        "inputSchema": _obj_schema(
            {
                "type": {"type": "string"},
                "q": {"type": "string"},
            }
        ),
    },
    {
        "name": "cms_access_inspect",
        "description": "Inspect effective policy and direct/inherited grants for one item.",
        "inputSchema": _obj_schema(
            {"targetType": {"type": "string"}, "targetKey": {"type": "string"}},
            ["targetType", "targetKey"],
        ),
    },
    {
        "name": "cms_access_set_policy",
        "description": "Set access mode, denied visibility (show_locked/hide), and preview mode.",
        "inputSchema": _obj_schema(
            {
                "targetType": {"type": "string"},
                "targetKey": {"type": "string"},
                "accessMode": {"type": "string"},
                "deniedVisibility": {"type": "string", "enum": ["show_locked", "hide"]},
                "previewMode": {
                    "type": "string",
                    "enum": ["none", "summary", "first_n_blocks"],
                },
                "previewBlocks": {"type": "integer", "minimum": 1, "maximum": 20},
                "note": {"type": "string"},
            },
            ["targetType", "targetKey", "accessMode"],
        ),
    },
    {
        "name": "cms_access_bulk_policy",
        "description": "Apply access policy across multiple content items atomically.",
        "inputSchema": _obj_schema(
            {
                "targets": {"type": "array", "items": {"type": "object"}},
                "accessMode": {"type": "string"},
                "deniedVisibility": {"type": "string", "enum": ["show_locked", "hide"]},
                "previewMode": {
                    "type": "string",
                    "enum": ["none", "summary", "first_n_blocks"],
                },
                "previewBlocks": {"type": "integer", "minimum": 1, "maximum": 20},
                "note": {"type": "string"},
            },
            ["targets", "accessMode"],
        ),
    },
    {
        "name": "cms_access_bulk_entitlements",
        "description": "Bulk grant or revoke allow/deny entitlements for accounts or groups.",
        "inputSchema": _obj_schema(
            {
                "action": {"type": "string", "enum": ["grant", "revoke"]},
                "effect": {"type": "string", "enum": ["allow", "deny"]},
                "targets": {"type": "array", "items": {"type": "object"}},
                "accountIds": {"type": "array", "items": {"type": "integer"}},
                "groupIds": {"type": "array", "items": {"type": "integer"}},
                "reason": {"type": "string"},
            },
            ["action", "targets"],
        ),
    },
]


def _dispatch_tool(client: CmsClient, name: str, args: dict[str, Any]) -> Any:
    handlers: dict[str, Callable[[], Any]] = {
        "cms_doctor": lambda: client.doctor(),
        "cms_get_schema": lambda: client.get_schema(),
        "cms_list_content": lambda: client.list_content(
            args["entity"],
            locale=args.get("locale"),
            status=args.get("status"),
            q=args.get("q"),
            page=args.get("page", 1),
            page_size=args.get("pageSize", 50),
        ),
        "cms_get_content": lambda: client.get_content(args["entity"], args["id"]),
        "cms_list_pages": lambda: client.list_pages(
            kind=args.get("kind"), locale=args.get("locale")
        ),
        "cms_get_page": lambda: client.get_page(args["pageId"]),
        "cms_get_site_settings": lambda: client.get_site_settings(args.get("locale")),
        "cms_list_media": lambda: client.list_media(
            q=args.get("q"),
            media_type=args.get("type"),
            page=args.get("page", 1),
            page_size=args.get("pageSize", 50),
        ),
        "cms_list_courses": lambda: client.list_courses(locale=args.get("locale")),
        "cms_list_roadmaps": lambda: client.list_roadmaps(locale=args.get("locale")),
        "cms_publication_jobs": lambda: client.publication_jobs(page=args.get("page", 1)),
        "cms_list_resumes": lambda: client.list_resumes(),
        "cms_get_resume": lambda: client.get_resume(args["variant"], args["locale"]),
        "cms_update_resume": lambda: client.update_resume(
            args["variant"],
            args["locale"],
            data=args["data"],
            title=args.get("title"),
            status=args.get("status"),
            if_match=args.get("ifMatch"),
        ),
        "cms_create_draft": lambda: client.create_draft(args["entity"], args["body"]),
        "cms_update_draft": lambda: client.update_draft(
            args["entity"], args["id"], args["body"], args["ifMatch"]
        ),
        "cms_update_page_sections": lambda: client.update_page_sections(
            args["pageId"],
            sections=args["sections"],
            if_match=args["ifMatch"],
            title=args.get("title"),
        ),
        "cms_update_site_settings": lambda: client.update_site_settings(
            args["body"], args["ifMatch"], locale=args.get("locale")
        ),
        "cms_upload_media": lambda: client.upload_media(
            args["filePath"],
            args["title"],
            sha256=args.get("sha256"),
            alt_text_fa=args.get("altTextFa"),
            alt_text_en=args.get("altTextEn"),
        ),
        "cms_validate_plan": lambda: client.validate_plan(args["plan"]),
        "cms_apply_plan": lambda: client.apply_plan(args["plan"], dry_run=args.get("dryRun", True)),
        "cms_transition_content": lambda: client.transition_content(
            args["entity"],
            args["id"],
            target_status=args["targetStatus"],
            if_match=args["ifMatch"],
            reason=args.get("reason", ""),
            confirm=args.get("confirm", False),
        ),
        "cms_publish_page": lambda: client.publish_page(
            args["pageId"], if_match=args["ifMatch"], confirm=args.get("confirm", False)
        ),
        "cms_publish_site_settings": lambda: client.publish_site_settings(
            args["locale"], if_match=args["ifMatch"], confirm=args.get("confirm", False)
        ),
        "cms_access_catalog": lambda: client.access_catalog(
            type_filter=args.get("type"), q=args.get("q")
        ),
        "cms_access_inspect": lambda: client.access_inspect_item(
            args["targetType"], args["targetKey"]
        ),
        "cms_access_set_policy": lambda: client.access_set_policy(
            args["targetType"],
            args["targetKey"],
            access_mode=args["accessMode"],
            denied_visibility=args.get("deniedVisibility", "show_locked"),
            preview_mode=args.get("previewMode", "summary"),
            preview_blocks=args.get("previewBlocks", 2),
            note=args.get("note", ""),
        ),
        "cms_access_bulk_policy": lambda: client.access_bulk_policy(
            args["targets"],
            access_mode=args["accessMode"],
            denied_visibility=args.get("deniedVisibility", "show_locked"),
            preview_mode=args.get("previewMode", "summary"),
            preview_blocks=args.get("previewBlocks", 2),
            note=args.get("note", ""),
        ),
        "cms_access_bulk_entitlements": lambda: client.access_bulk_entitlements(
            action=args["action"],
            effect=args.get("effect", "allow"),
            targets=args["targets"],
            account_ids=args.get("accountIds"),
            group_ids=args.get("groupIds"),
            reason=args.get("reason", ""),
        ),
    }
    if name not in handlers:
        raise BridgeError(f"Unknown tool: {name}")
    return handlers[name]()


def handle_message(client: CmsClient, msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 request and return its response (or None for notifications)."""
    method = msg.get("method")
    msg_id = msg.get("id")
    if msg_id is None:
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = msg.get("params") or {}
        tool_name = params.get("name", "")
        arguments = params.get("arguments") or {}
        try:
            data = _dispatch_tool(client, tool_name, arguments)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [
                        {"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}
                    ],
                    "isError": False,
                },
            }
        except (BridgeError, KeyError, TypeError, ValueError, OSError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio() -> int:
    client = CmsClient()
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Parse error"},
            }
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()
            continue
        if isinstance(msg, dict):
            resp = handle_message(client, msg)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(serve_stdio())
