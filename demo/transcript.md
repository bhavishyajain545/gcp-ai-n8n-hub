# Demo transcript: demo

## 00:00  Architecture

Project three of the series: n8n, self-hosted on the same cluster, as a tenant of the platform. n8n runs in queue mode, a main instance for the editor, forms and webhooks, two workers that execute, Redis between them, and task runners as sidecars. It holds no platform key. A sidecar in every pod swaps a dummy credential for a short-lived Keycloak token of one service account, so every model call goes through the LLM door from project two, with its guards, router and budget, and every tool call goes through the MCP gateway from project one, with its roles, approvals and audit. The use case is support: a customer writes in, an agent looks up the order and drafts a reply, and a person approves it before anything is sent. And the hub's own workflows become MCP tools for the rest of the platform.

## 00:58  The workflow in n8n

This is the n8n editor, and the workflows are code: generated in the repository, imported and published by the deploy script. The triage workflow: the form, the ticket in Postgres, a call to Presidio that masks personal data before any model sees it, a classification with model auto, so the semantic router picks the tier, then the agent: Gemini Flash with exactly one tool, a read-only SQL query through the MCP gateway. After it, n8n puts the real name back locally, queues the draft, and waits for a person.

## 01:33  A customer writes in

The customer side is a public n8n form. Arjun writes in with his name, e-mail, phone, order number, and an unhappy message. Submit, and the ticket is in; the execution runs on a worker.

## 01:50  Identity

Meanwhile, who is n8n on the platform? The sidecar listens on localhost only. The token it presents is service-account-n8n, role mcp-user, thirty minutes, audience agentgateway. The LLM door logs every call of that subject with model, tokens and duration, the MCP gateway logs its tool call, and Presidio's decisions for it are all passes: the workflow had already masked the message, so no round carried the customer's details.

## 02:19  The run

Back in n8n, the run is waiting for a person. Every node to that point is green: masked, classified, the agent made one tool call, and the draft was re-identified. The masking node shows what the model received: placeholders instead of the name, e-mail and phone.

## 02:38  A person approves

The support inbox is an n8n webhook too. The ticket is waiting, classified damaged and urgent, with the agent's summary: the order was already returned, so it escalates instead of promising a refund. The reviewer opens the form, the draft is addressed to Arjun by name, she adds a line, chooses Send, and the ticket is closed as sent. Nothing left n8n without a person.

## 03:03  The hub as MCP tools

Now the other direction. The hub is a target behind the platform MCP gateway. In ops-chat, alice asks which tickets are waiting for a person; the model picks hub open support tickets, the gateway checks her role and audits the call, and n8n runs the sub-workflow on a worker. The same tools are there for Claude Code.

## 03:27  Digest and blast radius

The ops digest is a bounded agent: four read-only calls, pods, events and error logs, then a verdict, every twelve hours or on demand as a tool. The first version let the agent explore and spent forty-five thousand tokens a run; the checklist brought it to about thirteen thousand. And the blast radius: with n8n scaled to zero, the gateway still lists the other thirty-three tools in under four seconds, and the hub's two come back with it. Before fail-open, one target down failed the list for everyone.

## 04:00  Wrap-up

In the repository: the sidecar, the workflows as code with a CI check that the committed JSON matches the generator, the manifests, the SQL, the drills, and the lessons, from gzip through a proxy to Gemini's thought signatures. Next in the series: an incident copilot on the same platform. Thanks for watching.
