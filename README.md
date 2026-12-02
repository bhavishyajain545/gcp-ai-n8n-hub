# n8n automation hub on the AI platform: workflows that use the platform's doors, and become its tools

> **Live environment: offline.** The cluster behind this project has been cleaned up; the narrated demo and the docs show it running, and [REBUILD.md](REBUILD.md) recreates it on your own domain.

[![architecture](docs/architecture.png)](demo/demo.mp4)

Third project of the AI-platform series, on the same GKE Autopilot cluster, Keycloak, Postgres and Cloudflare Tunnel
as the [MCP gateway](https://github.com/bhavishyajain545/gcp-ai-mcp-gateway) (project 1) and the
[LLM router](https://github.com/bhavishyajain545/gcp-ai-llm-router) (project 2). Self-hosted **n8n 2.49** runs the
business automations, and it is a well-behaved tenant of the platform:

1. **One identity, no long-lived key.** n8n's credentials point at a sidecar (`platform-auth`) that swaps a Keycloak
   client credential for a short-lived JWT of `service-account-n8n` (role `mcp-user`). Every model call goes through the
   **LLM door** (Presidio + NeMo guards, semantic router, 50k tokens/hour budget, cost ledger) and every tool call
   through the **MCP gateway** (CEL per role, approvals for destructive tools, audit), attributable to the hub.
2. **Support triage with a human in the loop.** A public n8n form takes a customer message. Presidio masks the personal
   data inside the workflow before any model sees it; a cheap classification uses model `auto` (the router picks the
   tier); an agent looks the order up through the MCP gateway (read-only SQL) and drafts a reply with placeholders;
   n8n puts the real name back locally; a person reviews, edits and approves in an n8n form; only then is it sent.
3. **Ops digest.** Every twelve hours (or on demand) an agent reads pods, Kubernetes warnings and Cloud Logging errors
   through the read-only platform tools and writes a short verdict for the team.
4. **n8n as an MCP server.** The hub's workflows are exposed as tools (`open_support_tickets`, `run_ops_digest`) behind
   the platform MCP gateway as target `hub`: ops-chat (project 2) and Claude Code see `hub_*` next to the other tools,
   under the caller's own Keycloak role and audit. The endpoint is reachable only from the gateway (header token, and
   the tunnel never serves `/mcp` on the public hostname).
5. **Run like a service.** Queue mode (main + 2 workers + Redis), external task runners (n8nio/runners sidecars),
   Postgres state, workflows as code (generated, imported and published by `deploy.sh`), owner and encryption key from
   Secret Manager, metrics on `/metrics`, logs to BigQuery.

- Demo video: [`demo/demo.mp4`](demo/demo.mp4) · docs: [`docs/index.html`](docs/index.html) · **Rebuild: [`REBUILD.md`](REBUILD.md)**
- Workflows: [`workflows/build.py`](workflows/build.py) · sidecar: [`authproxy/app.py`](authproxy/app.py) · manifests: [`k8s/`](k8s/)
- Hostnames: `n8n.jainosoft.com` (editor, `/form/support`, `/webhook/inbox`); the MCP endpoint is cluster-internal

## Measured (recorded run, 2026-12-01)

| | |
|---|---|
| Ticket | **55 s** from submit to a draft waiting for a person: masking, classification (auto → 3.8 Flash), one order lookup through the MCP gateway, the draft; the reviewer edited and approved it in the n8n form |
| Privacy | **0** model calls carried the customer's name, e-mail or phone: Presidio masks inside the workflow, and every guard decision for the hub was a pass |
| Tools | `hub_open_support_tickets` called from ops-chat as alice through the MCP gateway; an mcp-user sees **35** tools (33 + the hub's 2) |
| Budget | a ticket ≈ **4.9k** tokens (3 model calls); the bounded digest ≈ **13.5k** tokens in about 30 s (the first version: ~45k); the hub is one tenant with 50k tokens/hour |
| Platform | n8n scaled to 0: the gateway still lists the other **33** tools in **6.8 s** including the token (failOpen + 3 s connect timeout; before: HTTP 500 for everyone); the hub's 2 come back with it |

## How a support ticket flows

```
form (public) -> Ticket (code) -> Save ticket (hub.tickets)
  -> Mask personal data        presidio-guard /mask: "Arjun Nair, +91 ..." -> "<PERSON>, <IN_PHONE>"
  -> Classify (model auto)     LLM door -> semantic router -> tier; structured output {category, urgency}
  -> Triage agent              gemini-3.5-flash + MCP tool ops-db_query_readonly (via the MCP gateway, as the hub)
  -> Re-identify (in n8n)      placeholders -> real name, e-mail, phone; the model never had them
  -> Queue for review          status awaiting_approval, resume URL in the inbox
  -> Human approval            n8n Wait (form): edit the reply, Send or Reject
  -> Record decision           sent | rejected
```

## What is where

```
authproxy/   platform-auth sidecar: client-credentials JWT, /llm -> LLM door, /mcp -> MCP gateway (streams SSE)
workflows/   build.py (5 workflows as code), credentials.py (generated at deploy, never committed), export/ (JSON)
k8s/         namespace + NetworkPolicy, redis, n8n main + workers (runner + platform-auth sidecars)
sql/         database n8n, roles n8n/hub, schema hub (tickets, digests)
keycloak/    n8n-client.sh: confidential client n8n, service account with role mcp-user
terraform/   log sink for namespace n8n -> BigQuery audit
deploy.sh    full | secrets | db | images TAG | apps | workflows | wire (project 1: tunnel + gateway target)
smoke.sh     8 checks;  teardown.sh removes the hub only
```

## Rebuild

See [`REBUILD.md`](REBUILD.md): projects 1 and 2 first, then `./deploy.sh` (about 15 minutes).
