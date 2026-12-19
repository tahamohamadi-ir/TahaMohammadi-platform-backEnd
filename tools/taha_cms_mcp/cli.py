"""Ergonomic JSON CLI for ``tahamohamadi.ir`` CMS (terminal & non-MCP harnesses)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from scripts.cms_bridge import BridgeError
from tools.taha_cms_mcp.client import CmsClient


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="taha-cms", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor")
    sub.add_parser("schema")

    p_list = sub.add_parser("list")
    p_list.add_argument("entity")
    p_list.add_argument("--locale", choices=["fa", "en"])
    p_list.add_argument("--status")
    p_list.add_argument("--q")

    p_get = sub.add_parser("get")
    p_get.add_argument("entity")
    p_get.add_argument("id", type=int)

    p_create = sub.add_parser("draft-create")
    p_create.add_argument("entity")
    p_create.add_argument("--file", type=Path, required=True)

    p_update = sub.add_parser("draft-update")
    p_update.add_argument("entity")
    p_update.add_argument("id", type=int)
    p_update.add_argument("--file", type=Path, required=True)
    p_update.add_argument("--if-match", required=True)

    p_plist = sub.add_parser("page-list")
    p_plist.add_argument("--kind")
    p_plist.add_argument("--locale", choices=["fa", "en"])

    p_pget = sub.add_parser("page-get")
    p_pget.add_argument("page_id", type=int)

    p_pupdate = sub.add_parser("page-update")
    p_pupdate.add_argument("page_id", type=int)
    p_pupdate.add_argument("--file", type=Path, required=True)
    p_pupdate.add_argument("--if-match", required=True)

    p_upload = sub.add_parser("media-upload")
    p_upload.add_argument("--file", required=True)
    p_upload.add_argument("--title", required=True)
    p_upload.add_argument("--sha256")
    p_upload.add_argument("--alt-fa")
    p_upload.add_argument("--alt-en")

    p_pcheck = sub.add_parser("plan-check")
    p_pcheck.add_argument("plan", type=Path)

    p_papply = sub.add_parser("plan-apply")
    p_papply.add_argument("plan", type=Path)
    p_papply.add_argument(
        "--execute", action="store_true", help="Actually execute (default dry-run)"
    )

    args = parser.parse_args(argv)
    client = CmsClient()
    try:
        cmd = args.command
        if cmd == "doctor":
            out = client.doctor()
        elif cmd == "schema":
            out = client.get_schema()
        elif cmd == "list":
            out = client.list_content(args.entity, locale=args.locale, status=args.status, q=args.q)
        elif cmd == "get":
            out = client.get_content(args.entity, args.id)
        elif cmd == "draft-create":
            out = client.create_draft(args.entity, _load_json(args.file))
        elif cmd == "draft-update":
            out = client.update_draft(args.entity, args.id, _load_json(args.file), args.if_match)
        elif cmd == "page-list":
            out = client.list_pages(kind=args.kind, locale=args.locale)
        elif cmd == "page-get":
            out = client.get_page(args.page_id)
        elif cmd == "page-update":
            data = _load_json(args.file)
            out = client.update_page_sections(
                args.page_id,
                sections=data["sections"],
                if_match=args.if_match,
                title=data.get("title"),
            )
        elif cmd == "media-upload":
            out = client.upload_media(
                args.file,
                args.title,
                sha256=args.sha256,
                alt_text_fa=args.alt_fa,
                alt_text_en=args.alt_en,
            )
        elif cmd == "plan-check":
            out = client.validate_plan(_load_json(args.plan))
        elif cmd == "plan-apply":
            out = client.apply_plan(_load_json(args.plan), dry_run=not args.execute)
        else:
            raise BridgeError(f"Unknown command: {cmd}")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 1 if isinstance(out, dict) and out.get("state") == "partial_failure" else 0
    except (BridgeError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
