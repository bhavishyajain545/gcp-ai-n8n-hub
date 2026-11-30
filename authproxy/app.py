"""platform-auth: the only way n8n reaches the platform.

A sidecar in every n8n pod, listening on 127.0.0.1 only. n8n's credentials point at it with a dummy key; the sidecar
swaps that for a short-lived Keycloak JWT (client-credentials grant of the `n8n` client, refreshed before expiry)
and forwards:

  /llm/...  -> the LLM door of project 2 (agentgateway front: JWT, guards, router, token budget, cost log)
  /mcp      -> the MCP gateway of project 1 (agentgateway: CEL per role, approvals, audit)

So n8n holds no long-lived platform secret, and every call it makes is attributable to `service-account-n8n` in both
gateways' logs. Responses stream through (MCP Streamable HTTP answers with SSE).
"""
from __future__ import annotations

import asyncio
import os
import time

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

ISSUER = os.environ["ISSUER"]  # in-cluster realm URL, e.g. http://keycloak.mcp.svc.cluster.local:8080/realms/mcp
CLIENT_ID = os.environ.get("CLIENT_ID", "n8n")
CLIENT_SECRET = os.environ["CLIENT_SECRET"]
UPSTREAMS = {
    "llm": os.environ.get("LLM_URL", "http://llm-gateway.llm.svc.cluster.local:4000"),
    "mcp": os.environ.get("MCP_URL", "http://agentgateway.mcp.svc.cluster.local:3000"),
}
# hop-by-hop and auth headers never forwarded as-is
DROP = {"host", "authorization", "content-length", "connection", "keep-alive", "transfer-encoding", "te", "upgrade", "accept-encoding"}

_token = {"value": "", "exp": 0.0}
_lock = asyncio.Lock()
_client = httpx.AsyncClient(timeout=httpx.Timeout(300, connect=10))
stats = {"tokens_minted": 0, "requests": 0, "errors": 0}


async def token() -> str:
    if time.time() < _token["exp"] - 30:
        return _token["value"]
    async with _lock:
        if time.time() < _token["exp"] - 30:
            return _token["value"]
        # In-cluster token endpoint; the issuer in the JWT is still the public URL because project 1 pins
        # KC_HOSTNAME to it, so both gateways accept the token.
        r = await _client.post(f"{ISSUER}/protocol/openid-connect/token",
                               data={"grant_type": "client_credentials", "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET})
        r.raise_for_status()
        tok = r.json()
        _token.update(value=tok["access_token"], exp=time.time() + int(tok.get("expires_in", 300)))
        stats["tokens_minted"] += 1
        return _token["value"]


async def proxy(request: Request):
    target = request.path_params["target"]
    rest = request.path_params.get("rest", "")
    base = UPSTREAMS.get(target)
    if not base:
        return JSONResponse({"error": f"unknown upstream {target}"}, status_code=404)
    stats["requests"] += 1
    url = f"{base}/{rest}" if target == "llm" else f"{base}/mcp{('/' + rest) if rest else ''}"
    if request.url.query:
        url += "?" + request.url.query
    headers = {k: v for k, v in request.headers.items() if k.lower() not in DROP}
    try:
        headers["authorization"] = f"Bearer {await token()}"
    except Exception as exc:
        stats["errors"] += 1
        return JSONResponse({"error": f"token: {str(exc)[:200]}"}, status_code=502)
    headers["x-caller"] = "n8n"
    # Bytes are streamed through untouched (SSE must not be buffered), so ask upstream for an uncompressed body;
    # otherwise httpx's default Accept-Encoding brings back gzip that n8n cannot read without the header.
    headers["accept-encoding"] = "identity"
    body = await request.body()
    req = _client.build_request(request.method, url, headers=headers, content=body)
    try:
        resp = await _client.send(req, stream=True)
    except Exception as exc:
        stats["errors"] += 1
        return JSONResponse({"error": f"upstream: {str(exc)[:200]}"}, status_code=502)
    out = {k: v for k, v in resp.headers.items() if k.lower() not in DROP | {"content-encoding"}}

    async def body_iter():
        try:
            async for chunk in resp.aiter_raw():
                yield chunk
        finally:
            await resp.aclose()

    return StreamingResponse(body_iter(), status_code=resp.status_code, headers=out)


async def health(_: Request):
    return JSONResponse({"ok": True, "token_valid_s": max(0, int(_token["exp"] - time.time())), **stats})


METHODS = ["GET", "POST", "DELETE", "PUT", "PATCH", "OPTIONS"]
app = Starlette(routes=[
    Route("/healthz", health),
    Route("/{target}", proxy, methods=METHODS),
    Route("/{target}/{rest:path}", proxy, methods=METHODS),
])
