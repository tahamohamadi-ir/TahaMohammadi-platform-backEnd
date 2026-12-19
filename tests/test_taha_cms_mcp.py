"""Unit tests for the taha-cms MCP stdio server and client."""

from __future__ import annotations

import json

from tools.taha_cms_mcp.client import CmsClient
from tools.taha_cms_mcp.server import PROTOCOL_VERSION, TOOLS, handle_message


class _FakeBridge:
    token = "tm_adm_fake_token_for_tests"

    def __init__(self):
        self.calls: list[tuple] = []

    def doctor(self):
        return {"/health/": 200}

    def request(self, method, path, *, body=None, if_match=None, apply=False):
        self.calls.append((method, path, body, if_match, apply))
        return {"ok": True, "method": method, "path": path, "apply": apply}


def test_mcp_initialize_and_tools_list():
    client = CmsClient(bridge=_FakeBridge())
    init = handle_message(client, {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert init["result"]["protocolVersion"] == PROTOCOL_VERSION
    assert init["result"]["serverInfo"]["name"] == "taha-cms"

    listed = handle_message(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    names = {t["name"] for t in listed["result"]["tools"]}
    assert {"cms_doctor", "cms_list_content", "cms_create_draft", "cms_publish_page"} <= names
    assert len(listed["result"]["tools"]) == len(TOOLS)

    # Notification returns None
    assert handle_message(client, {"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_mcp_validate_and_dry_run_apply_do_not_write():
    bridge = _FakeBridge()
    client = CmsClient(bridge=bridge)
    plan = {
        "operations": [
            {"method": "POST", "path": "/content/book", "body": {"title": "Book", "locale": "fa"}}
        ]
    }
    resp = handle_message(
        client,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "cms_apply_plan", "arguments": {"plan": plan}},
        },
    )
    assert resp["result"]["isError"] is False
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert payload["state"] == "review_only"
    assert bridge.calls == []


def test_mcp_publish_refused_without_confirm_true():
    bridge = _FakeBridge()
    client = CmsClient(bridge=bridge)
    resp = handle_message(
        client,
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "cms_publish_page",
                "arguments": {"pageId": 1, "ifMatch": "2026-12-01T00:00:00Z", "confirm": False},
            },
        },
    )
    assert resp["result"]["isError"] is True
    assert "confirm=True" in resp["result"]["content"][0]["text"]
    assert bridge.calls == []


def test_mcp_create_draft_forces_draft_status():
    bridge = _FakeBridge()
    client = CmsClient(bridge=bridge)
    resp = handle_message(
        client,
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {
                "name": "cms_create_draft",
                "arguments": {
                    "entity": "talk",
                    "body": {"title": "Seminar", "locale": "en", "status": "published"},
                },
            },
        },
    )
    assert resp["result"]["isError"] is False
    assert bridge.calls[0][0] == "POST"
    assert bridge.calls[0][1] == "/content/talk"
    assert bridge.calls[0][2]["status"] == "draft"
