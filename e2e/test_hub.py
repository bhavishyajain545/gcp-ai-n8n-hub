"""Live conformance of the n8n hub (runs in CI against the real platform)."""
import json
import os

import httpx
import pytest

DOMAIN = os.environ.get("DOMAIN", "jainosoft.com")
N8N = f"https://n8n.{DOMAIN}"
MCP = f"https://mcp.{DOMAIN}/mcp"
UA = {"user-agent": "hub-conformance/1.0"}


def get(path: str) -> httpx.Response:
    return httpx.get(N8N + path, headers=UA, timeout=30, follow_redirects=False)


def test_editor_up():
    assert get("/").status_code == 200


def test_support_form_public():
    r = get("/form/support")
    assert r.status_code == 200 and "Contact support" in r.text


def test_inbox_page():
    r = get("/webhook/inbox")
    assert r.status_code == 200 and "Support inbox" in r.text


def test_mcp_endpoint_not_public():
    assert get("/mcp/hub").status_code == 404


@pytest.fixture(scope="module")
def ci_token() -> str:
    secret = os.environ.get("CI_CLIENT_SECRET")
    if not secret:
        pytest.skip("CI_CLIENT_SECRET not set")
    r = httpx.post(f"https://auth.{DOMAIN}/realms/mcp/protocol/openid-connect/token", headers=UA, timeout=30,
                   data={"grant_type": "client_credentials", "client_id": "ci", "client_secret": secret})
    r.raise_for_status()
    return r.json()["access_token"]


def _rpc(c: httpx.Client, sid: str | None, payload: dict) -> tuple[dict | None, str | None]:
    h = {"accept": "application/json, text/event-stream", "content-type": "application/json", "mcp-protocol-version": "2025-06-18"}
    if sid:
        h["mcp-session-id"] = sid
    r = c.post(MCP, json=payload, headers=h)
    r.raise_for_status()
    sid = r.headers.get("mcp-session-id", sid)
    if not r.content:
        return None, sid
    if r.headers.get("content-type", "").startswith("text/event-stream"):
        for line in r.text.splitlines():
            if line.startswith("data:"):
                msg = json.loads(line[5:])
                if msg.get("id") == payload.get("id"):
                    return msg, sid
        return None, sid
    return r.json(), sid


def test_hub_tools_behind_the_gateway(ci_token):
    with httpx.Client(timeout=60, headers={**UA, "authorization": f"Bearer {ci_token}"}) as c:
        _, sid = _rpc(c, None, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ci", "version": "1"}}})
        _rpc(c, sid, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        msg, _ = _rpc(c, sid, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {t["name"] for t in msg["result"]["tools"]}
        assert {"hub_open_support_tickets", "hub_run_ops_digest"} <= names
