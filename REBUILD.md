# Rebuild

```bash
# 0. projects 1 (gcp-ai-mcp-gateway) and 2 (gcp-ai-llm-router) are running: cluster, Keycloak, Postgres, tunnel,
#    MCP gateway, LLM door, presidio-guard. Clone this repo next to them (../09-mcp-gateway is project 1).
# 1. from WSL/Linux with gcloud, kubectl, terraform, python3 (+ bcrypt), envsubst:
./deploy.sh            # terraform -> secrets -> db -> sidecar image -> n8n -> workflows -> wire into project 1 -> smoke
# owner sign-in: admin@<domain>, password = platform-secrets.N8N_OWNER_PASSWORD
```

Everything generated (encryption key, DB passwords, Redis password, runner token, Keycloak client secret, hub MCP
token, owner password) is added once to Secret Manager `platform-secrets`; a re-run reuses them.

## Gotchas

- **n8n 2.x: workflows are published, not activated.** `n8n import:workflow` imports inactive; `n8n publish:workflow
  --id=` publishes the current version; webhooks, forms, the schedule and the MCP trigger register at start, so
  `deploy.sh workflows` restarts main and workers after publishing. Fixed workflow and credential ids keep sub-workflow
  references stable across rebuilds.
- **Credentials as code.** `n8n import:credentials` accepts the decrypted export format and encrypts with
  `N8N_ENCRYPTION_KEY`; `workflows/credentials.py` writes it from Secret Manager into the pod, nothing is committed.
- **Owner without the UI.** `N8N_INSTANCE_OWNER_MANAGED_BY_ENV=true` + `N8N_INSTANCE_OWNER_PASSWORD_HASH` (a bcrypt
  hash, not the password) re-applies the owner on every start.
- **Task runners (2.x).** External mode: `n8nio/runners` (same tag as n8n) as a sidecar, broker on 127.0.0.1:5679.
  Only pods that execute need one: with `OFFLOAD_MANUAL_EXECUTIONS_TO_WORKERS=true` the main instance starts no broker.
  `N8N_RUNNERS_AUTO_SHUTDOWN_TIMEOUT=0` keeps runners warm (a cold start cost 16 s on the first Code node).
- **Do not start the CLI while the server migrates.** `n8n import:*` in a second process during first start raced the
  migrations (SQLite: duplicate column); wait for `/healthz/readiness`.
- **Responses API off.** `lmChatOpenAi` 1.3 defaults to OpenAI's Responses API; the door speaks Chat Completions, so
  every model node sets `responsesApiEnabled: false`. Model id is free text (`auto`, `gemini-3.5-flash`).
- **The sidecar must not pass gzip through blindly.** httpx sends `Accept-Encoding: gzip` by default; streaming the raw
  bytes while dropping `Content-Encoding` gave n8n an unreadable body. The sidecar asks upstream for `identity`.
- **Personal data in tool rounds.** The door's request guard can only rewrite role+content messages (project 2), so an
  agent's later tool rounds would carry the raw message. The triage workflow masks once with presidio-guard `/mask`
  before any model node; the guard log shows `unmasked` for any round that still carries personal data.
  Presidio also read the identifier `placed_at` as a PERSON: prompts spell columns out in prose.
- **Gemini 3 thought signatures and parallel tool calls.** Gemini signs only the first of several parallel function
  calls; n8n's agent sends the follow-up without the other signatures and Vertex answers 400 ("missing
  thought_signature"). `parallel_tool_calls: false` is ignored by the Vertex OpenAI endpoint; "call exactly one tool
  per step" in the system message works (3/3). The triage agent also gets a single tool and the exact query.
- **Long tool-call ids vs the router.** As in project 2, a tool loop through `auto` breaks on the router's codec limit;
  the agents use pinned tiers, the classification step (no tools) uses `auto`.
- **The hub is one tenant.** The door's token budget is per JWT subject (50k tokens/hour). A ticket costs about
  about 4.9k tokens; testing can exhaust it (429 "rate limit exceeded" in n8n). agentgateway applies one
  limit to every subject; a higher tenant limit needs its own route or policy.
- **MCP Server Trigger in queue mode.** It lives on the main instance (single replica); its tool sub-workflows run on
  the workers. The public tunnel route blocks `^/mcp` on n8n.<domain>; the gateway reaches it in-cluster with the
  `x-hub-token` header set as a per-target policy (`requestHeaderModifier`), and project 1 keeps its rendered config in
  a Secret because of that token.
- **Bound the agents.** The first ops digest let the agent explore: 8 rounds, the context grew 3k -> 9k tokens per
  round, about 45k tokens per run (most of the hub's hourly budget, four times a day). A fixed checklist of four
  read-only calls with small limits on gemini-3.5-flash: 5 model calls, 13.5k tokens, 32 s. The triage agent got one
  tool and the exact query: 3 model calls, ~4.9k tokens per ticket.
- **One target down must not take the gateway down.** Measured: with n8n scaled to 0, the gateway's `tools/list`
  failed for everyone (HTTP 500 "failed to send message"). Project 1 now sets `failureMode: failOpen` on the MCP
  backend (the hub's tools drop out, the other 33 keep working) and a 3 s `tcp.connectTimeout` on the hub target
  (degraded listing took 62 s without it, 3.6 s with it).
- **WSL Docker for local tests** stops when the WSL VM idles; keep a `sleep` running in WSL while a local n8n is up.
- **YAML anchors do not cross `---` documents**; the worker spec repeats the sidecars.
