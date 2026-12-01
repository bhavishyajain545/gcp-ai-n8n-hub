"""Generate the hub's n8n workflows as JSON (python workflows/build.py -> workflows/*.json).

Workflows are code: generated here, committed, imported by deploy.sh with `n8n import:workflow` and published with
`n8n publish:workflow`. Credentials are generated at deploy time from Secret Manager (workflows/credentials.py),
never committed; the workflows reference them by fixed id.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent

# credential ids (fixed, created by credentials.py)
LLM = {"openAiApi": {"id": "hubCredLlmDoor01", "name": "LLM door (platform-auth sidecar)"}}
PG = {"postgres": {"id": "hubCredPgHub0001", "name": "hub database"}}
MCP_HDR = {"httpHeaderAuth": {"id": "hubCredMcpHdr001", "name": "hub MCP token"}}

# workflow ids (fixed, so sub-workflow references and publish commands are stable)
WF = {
    "triage": "hubWfTriage00001",
    "inbox": "hubWfInbox000001",
    "digest": "hubWfDigest00001",
    "tickets": "hubWfTickets0001",
    "mcp": "hubWfMcpServer01",
}

SIDECAR_MCP = "http://127.0.0.1:8099/mcp"
READ_DB_TOOLS = ["ops-db_query_readonly", "ops-db_describe_table", "ops-db_list_tables"]
READ_OPS_TOOLS = ["ops-k8s_list_pods", "ops-k8s_recent_events", "ops-cloud_recent_error_logs"]


def nid(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "n8n-hub/" + name))


def node(name, typ, ver, pos, params=None, creds=None, **extra):
    n = {"parameters": params or {}, "id": nid(name), "name": name, "type": typ, "typeVersion": ver, "position": list(pos)}
    if creds:
        n["credentials"] = creds
    n.update(extra)
    return n


def note(name, pos, text, w=360, h=220, color=7):
    return node(name, "n8n-nodes-base.stickyNote", 1, pos, {"content": text, "width": w, "height": h, "color": color})


def main_conn(*chain):
    c = {}
    for a, b in zip(chain, chain[1:]):
        c.setdefault(a, {"main": [[]]})["main"][0].append({"node": b, "type": "main", "index": 0})
    return c


def ai_conn(c, src, dst, kind):
    c.setdefault(src, {}).setdefault(kind, [[]])[0].append({"node": dst, "type": kind, "index": 0})


def merge(*cs):
    out = {}
    for c in cs:
        for k, v in c.items():
            for kind, lists in v.items():
                tgt = out.setdefault(k, {}).setdefault(kind, [[] for _ in lists])
                while len(tgt) < len(lists):
                    tgt.append([])
                for i, l in enumerate(lists):
                    tgt[i].extend(l)
    return out


def llm(name, model, pos, temperature=0.2):
    return node(name, "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.3, pos, {
        "model": {"__rl": True, "mode": "id", "value": model},
        "responsesApiEnabled": False,  # the door speaks Chat Completions, not the Responses API
        "options": {"temperature": temperature, "timeout": 120000, "maxRetries": 1},
    }, LLM)


def mcp_tools(name, pos, tools):
    return node(name, "@n8n/n8n-nodes-langchain.mcpClientTool", 1.4, pos, {
        "endpointUrl": SIDECAR_MCP, "serverTransport": "httpStreamable", "authentication": "none",
        "include": "selected", "includeTools": tools, "options": {"timeout": 60000},
    })


def workflow(key, name, nodes, connections, tags=(), settings=None):
    return {"id": WF[key], "name": name, "nodes": nodes, "connections": connections, "active": False,
            "settings": {"executionOrder": "v1", "saveManualExecutions": True, "callerPolicy": "workflowsFromSameOwner", **(settings or {})},
            "pinData": {}, "meta": {"templateCredsSetupCompleted": True}}


# ---------------------------------------------------------------------------------------------------------------
# 1. Support triage: form -> classify (auto) -> agent with MCP tools (pinned tier) -> re-identify -> human approval
# ---------------------------------------------------------------------------------------------------------------
# Gemini 3 signs only the first of several parallel function calls; n8n's agent sends the follow-up without the other
# signatures and Vertex answers 400. One call per step keeps every call signed.
ONE_TOOL_PER_STEP = "Call exactly ONE tool per step and wait for its result before the next call.\n"

CLASSIFY_PROMPT = (
    "Classify this customer support message.\n"
    "category: one of refund, delivery, damaged, account, other.\n"
    "urgency: low, normal or high (high = angry, repeated, or money stuck for more than a week).\n"
    "Message (personal data already masked):\n{{ $('Mask personal data').item.json.messages[0].content }}"
)
AGENT_SYSTEM = (
    "You are the support desk assistant of a small online shop. You draft replies; a human approves them.\n"
    + ONE_TOOL_PER_STEP +
    # (column names are written out in prose: Presidio reads the identifier "placed_at" as a person's name)
    "Facts come only from the operations database through your tool. Look the order up with exactly one read-only "
    "query: SELECT id, amount, status, placed_at AS order_date FROM orders WHERE id = <order id>. Never query "
    "customers (you do not need personal data). Personal data in the message arrives masked as <PERSON>, <EMAIL_ADDRESS>, <IN_PHONE>: keep the "
    "placeholders exactly as they are and address the customer as <PERSON>.\n"
    "Reply in the customer's language, 80-140 words, concrete: order status, amount, what happens next. Never promise "
    "a refund the data does not support (status returned or delivered more than 30 days ago = escalate)."
)
AGENT_PROMPT = (
    "Ticket {{ $('Ticket').item.json.ticket_id }} · category {{ $json.output.category }} · urgency {{ $json.output.urgency }}\n"
    "Order id: {{ $('Ticket').item.json.order_id }}\n"
    "Customer message (personal data already masked):\n{{ $('Mask personal data').item.json.messages[0].content }}"
)
REIDENTIFY = r"""// The model only ever saw placeholders. Put the real values back here, inside n8n, for the human reviewer.
const t = $('Ticket').first().json;
const a = $('Triage agent').first().json.output;
const c = $('Classify (model auto)').first().json.output;
const fill = s => String(s || '')
  .replaceAll('<PERSON>', t.name.split(' ')[0])
  .replaceAll('<EMAIL_ADDRESS>', t.email)
  .replaceAll('<IN_PHONE>', t.phone || 'our support line')
  .replaceAll('<PHONE_NUMBER>', t.phone || 'our support line');
return [{ json: {
  ticket_id: t.ticket_id, name: t.name, email: t.email, order_id: t.order_id,
  category: c.category, urgency: c.urgency,
  order_status: a.order_status || '', summary: a.summary || '',
  draft: fill(a.reply), model_saw: a.reply,
  approve_url: $execution.resumeFormUrl,
} }];"""

TICKET_CODE = r"""const f = $json;
const id = 'T-' + Date.now().toString(36).toUpperCase();
return [{ json: {
  ticket_id: id,
  name: f['Your name'], email: f['Email'], phone: f['Phone (optional)'] || '',
  order_id: Number(f['Order number']) || null,
  message: f['How can we help?'],
} }];"""

DARK_FORM_CSS = (
    ":root{--font-family:ui-sans-serif,system-ui,'Segoe UI',sans-serif;--font-size-label:16px;--font-size-input:16px;--font-size-header:26px;"
    "--font-size-paragraph:15px;--color-background:#0b1020;--color-card-bg:#121a2f;--color-card-border:#223055;--color-card-shadow:rgba(0,0,0,.3);"
    "--color-header:#e8ecf5;--color-label:#c9d6ff;--color-input-border:#223055;--color-input-text:#e8ecf5;--color-focus-border:#6aa6ff;"
    "--color-submit-btn-bg:#2f6fe4;--color-header-subtext:#8b97b8;--color-link:#8b97b8;--color-required:#f5b942}"
    "input,textarea,select{background:#0b1326!important;color:#e8ecf5!important}"
)

triage_nodes = [
    note("About", [-220, -260], "## Support triage (human in the loop)\nForm → **classify with model `auto`** (the semantic router picks the tier) → **agent with MCP tools** "
         "(order lookup through the MCP gateway as `service-account-n8n`, read-only) → re-identify inside n8n → **a human approves** in an n8n form → sent.\n\n"
         "Every model call: Keycloak JWT → Presidio + NeMo → budget → Vertex AI. The model never sees the customer's name, e-mail or phone.", 520, 230, 5),
    node("Customer form", "n8n-nodes-base.formTrigger", 2.5, [0, 0], {
        "formTitle": "Contact support", "formDescription": "Tell us what went wrong with your order. We usually answer within a few hours.",
        "formFields": {"values": [
            {"fieldLabel": "Your name", "fieldName": "Your name", "requiredField": True},
            {"fieldLabel": "Email", "fieldName": "Email", "fieldType": "email", "requiredField": True},
            {"fieldLabel": "Phone (optional)", "fieldName": "Phone (optional)"},
            {"fieldLabel": "Order number", "fieldName": "Order number", "fieldType": "number", "requiredField": True},
            {"fieldLabel": "How can we help?", "fieldName": "How can we help?", "fieldType": "textarea", "requiredField": True},
        ]},
        "responseMode": "onReceived",
        "options": {"path": "support", "buttonLabel": "Send to support", "appendAttribution": False, "customCss": DARK_FORM_CSS,
                    "respondWithOptions": {"values": {"respondWith": "text", "formSubmittedText": "Thanks, your ticket is in. A person reviews every reply before it is sent."}}},
    }, webhookId="hub-support-form"),
    node("Ticket", "n8n-nodes-base.code", 2, [220, 0], {"jsCode": TICKET_CODE}),
    node("Save ticket", "n8n-nodes-base.postgres", 2.8, [440, 0], {
        "operation": "executeQuery",
        "query": "INSERT INTO hub.tickets (ticket_id, name, email, order_id, message, status) VALUES ($1, $2, $3, $4, $5, 'triage') RETURNING ticket_id",
        "options": {"queryReplacement": "={{ [$json.ticket_id, $json.name, $json.email, $json.order_id, $json.message] }}"},
    }, PG),
    node("Classify (model auto)", "@n8n/n8n-nodes-langchain.chainLlm", 1.9, [660, 0], {
        "promptType": "define", "text": "=" + CLASSIFY_PROMPT, "hasOutputParser": True,
    }),
    llm("LLM door · auto", "auto", [600, 220], 0),
    node("Category schema", "@n8n/n8n-nodes-langchain.outputParserStructured", 1.3, [760, 220], {
        "schemaType": "fromJson", "jsonSchemaExample": json.dumps({"category": "refund", "urgency": "normal"}, indent=2)}),
    node("Triage agent", "@n8n/n8n-nodes-langchain.agent", 3.1, [1000, 0], {
        "promptType": "define", "text": "=" + AGENT_PROMPT, "hasOutputParser": True,
        "options": {"systemMessage": AGENT_SYSTEM, "maxIterations": 6, "enableStreaming": False},
    }),
    # pinned: Gemini 3 tool-call ids exceed the router's codec limit (project 2 REBUILD.md), so a tool loop stays on one tier
    llm("LLM door · gemini-3.5-flash", "gemini-3.5-flash", [900, 220]),
    mcp_tools("MCP gateway · ops-db (read)", [1060, 220], ["ops-db_query_readonly"]),
    node("Reply schema", "@n8n/n8n-nodes-langchain.outputParserStructured", 1.3, [1220, 220], {
        "schemaType": "fromJson", "jsonSchemaExample": json.dumps({"order_status": "shipped", "summary": "one line for the agent", "reply": "Hi <PERSON>, ..."}, indent=2)}),
    node("Re-identify (in n8n)", "n8n-nodes-base.code", 2, [1320, 0], {"jsCode": REIDENTIFY}),
    node("Queue for review", "n8n-nodes-base.postgres", 2.8, [1540, 0], {
        "operation": "executeQuery",
        "query": "UPDATE hub.tickets SET status='awaiting_approval', category=$2, urgency=$3, order_status=$4, summary=$5, draft=$6, model_saw=$7, approve_url=$8, updated_at=now() WHERE ticket_id=$1",
        "options": {"queryReplacement": "={{ [$json.ticket_id, $json.category, $json.urgency, $json.order_status, $json.summary, $json.draft, $json.model_saw, $json.approve_url] }}"},
    }, PG, alwaysOutputData=True),
    node("Human approval", "n8n-nodes-base.wait", 1.1, [1760, 0], {
        "resume": "form",
        "formTitle": "={{ 'Review reply · ' + $('Re-identify (in n8n)').item.json.ticket_id }}",
        "formDescription": "={{ 'Order #' + $('Re-identify (in n8n)').item.json.order_id + ' · ' + $('Re-identify (in n8n)').item.json.category + ' / ' + $('Re-identify (in n8n)').item.json.urgency + '\\n' + $('Re-identify (in n8n)').item.json.summary }}",
        "formFields": {"values": [
            {"fieldLabel": "Reply to send", "fieldName": "reply", "fieldType": "textarea", "requiredField": True,
             "defaultValue": "={{ $('Re-identify (in n8n)').item.json.draft }}"},
            {"fieldLabel": "Decision", "fieldName": "decision", "fieldType": "dropdown", "requiredField": True,
             "fieldOptions": {"values": [{"option": "Send"}, {"option": "Reject"}]}},
        ]},
        "responseMode": "onReceived",
        "limitWaitTime": True, "limitType": "afterTimeInterval", "resumeAmount": 3, "resumeUnit": "days",
        "options": {"appendAttribution": False, "respondWithOptions": {"values": {"respondWith": "text", "formSubmittedText": "Recorded. The ticket is closed."}}},
    }, webhookId="hub-approval"),
    node("Record decision", "n8n-nodes-base.postgres", 2.8, [1980, 0], {
        "operation": "executeQuery",
        "query": "UPDATE hub.tickets SET status = CASE WHEN $2 = 'Send' THEN 'sent' ELSE 'rejected' END, final_reply=$3, decided_at=now(), updated_at=now() WHERE ticket_id=$1",
        # n8n form answers are keyed by the field label
        "options": {"queryReplacement": "={{ [$('Re-identify (in n8n)').item.json.ticket_id, $json['Decision'] || 'Reject', $json['Reply to send'] || ''] }}"},
    }, PG),
]
# Presidio masks the message once, inside the workflow, before any model sees it: the gateway's request guard cannot
# rewrite tool-calling rounds (webhooks get role+content only), so the agent's later rounds would carry the raw text.
for _n in triage_nodes:
    if _n["type"] != "n8n-nodes-base.stickyNote" and _n["position"][0] >= 600:
        _n["position"][0] += 220
triage_nodes.append(node("Mask personal data", "n8n-nodes-base.httpRequest", 4.2, [660, 0], {
    "method": "POST", "url": "http://presidio-guard.llm.svc.cluster.local:8000/mask",
    "sendBody": True, "contentType": "json", "specifyBody": "json",
    "jsonBody": "={{ JSON.stringify({ messages: [{ role: 'user', content: $('Ticket').item.json.message }] }) }}",
    "options": {"timeout": 20000}}))
triage_conn = merge(
    main_conn("Customer form", "Ticket", "Save ticket", "Mask personal data", "Classify (model auto)", "Triage agent", "Re-identify (in n8n)", "Queue for review", "Human approval", "Record decision"),
)
ai_conn(triage_conn, "LLM door · auto", "Classify (model auto)", "ai_languageModel")
ai_conn(triage_conn, "Category schema", "Classify (model auto)", "ai_outputParser")
ai_conn(triage_conn, "LLM door · gemini-3.5-flash", "Triage agent", "ai_languageModel")
ai_conn(triage_conn, "MCP gateway · ops-db (read)", "Triage agent", "ai_tool")
ai_conn(triage_conn, "Reply schema", "Triage agent", "ai_outputParser")

# ---------------------------------------------------------------------------------------------------------------
# 2. Inbox page: GET /webhook/inbox -> tickets + digests -> HTML
# ---------------------------------------------------------------------------------------------------------------
INBOX_HTML = r"""const t = $('Tickets').all().map(i => i.json).filter(r => r.ticket_id);
const d = $('Latest digest').first()?.json || {};
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const pill = s => `<span class="p ${esc(s)}">${esc(s).replace('_',' ')}</span>`;
const rows = t.map(r => `<tr><td><b>${esc(r.ticket_id)}</b><div class="m">${esc(new Date(r.created_at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}))}</div></td>
<td>${esc(r.name)}<div class="m">order #${esc(r.order_id)}</div></td><td>${esc(r.category||'')}<div class="m">${esc(r.urgency||'')}</div></td>
<td class="w">${esc(r.summary || r.message).slice(0,180)}</td><td>${pill(r.status)}</td>
<td>${r.status==='awaiting_approval' && r.approve_url ? `<a class="b" href="${esc(r.approve_url)}">Review &amp; approve</a>` : esc(r.decided_at ? new Date(r.decided_at).toLocaleTimeString('en-IN',{timeZone:'Asia/Kolkata'}) : '')}</td></tr>`).join('');
const html = `<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Support inbox</title>
<style>body{margin:0;font:14px/1.45 ui-sans-serif,system-ui,Segoe UI,sans-serif;background:#0b1020;color:#e8ecf5}header{padding:14px 22px;border-bottom:1px solid #223055;background:#0e1529;display:flex;gap:12px;align-items:baseline}
header b{font-size:17px}.m{color:#8b97b8;font-size:12px}main{max-width:1200px;margin:0 auto;padding:18px 22px}table{width:100%;border-collapse:collapse;background:#121a2f;border:1px solid #223055;border-radius:12px;overflow:hidden}
th,td{padding:9px 12px;border-bottom:1px solid #223055;text-align:left;vertical-align:top}th{color:#8b97b8;font-weight:500;font-size:12px;text-transform:uppercase;letter-spacing:.5px}.w{max-width:380px;color:#c9d6ff}
.p{display:inline-block;padding:1px 9px;border-radius:999px;border:1px solid #223055;font-size:12px}.awaiting_approval{color:#f5b942;border-color:#f5b94266}.sent{color:#36c38c;border-color:#36c38c66}.rejected{color:#ff6b6b;border-color:#ff6b6b66}.triage{color:#6aa6ff}
a.b{display:inline-block;padding:6px 12px;border-radius:8px;background:#2f6fe4;color:#fff;text-decoration:none;font-weight:600;font-size:13px}h2{font-size:12px;color:#8b97b8;text-transform:uppercase;letter-spacing:.6px;margin:24px 0 8px}
pre{white-space:pre-wrap;background:#121a2f;border:1px solid #223055;border-radius:12px;padding:12px 14px;color:#c9d6ff;font:13px/1.5 ui-sans-serif,system-ui}</style></head><body>
<header><b>Support inbox</b><span class="m">n8n hub · every reply drafted by the agent, sent only after a person approves · ${t.filter(r=>r.status==='awaiting_approval').length} waiting</span></header><main>
<table><tr><th>ticket</th><th>customer</th><th>class</th><th>summary</th><th>status</th><th></th></tr>${rows || '<tr><td colspan=6 class="m">no tickets yet: open /form/support</td></tr>'}</table>
<h2>ops digest · ${esc(d.created_at ? new Date(d.created_at).toLocaleString('en-IN',{timeZone:'Asia/Kolkata'}) : 'not run yet')}</h2><pre>${esc(d.body || 'The scheduled ops digest has not run yet.')}</pre></main></body></html>`;
return [{ json: { html } }];"""

inbox_nodes = [
    node("GET /webhook/inbox", "n8n-nodes-base.webhook", 2.2, [0, 0], {"path": "inbox", "httpMethod": "GET", "responseMode": "responseNode", "options": {}}, webhookId="hub-inbox"),
    node("Tickets", "n8n-nodes-base.postgres", 2.8, [220, 0], {
        "operation": "executeQuery", "query": "SELECT * FROM hub.tickets ORDER BY created_at DESC LIMIT 30", "options": {}}, PG, alwaysOutputData=True),
    node("Latest digest", "n8n-nodes-base.postgres", 2.8, [440, 0], {
        "operation": "executeQuery", "query": "SELECT body, created_at FROM hub.digests ORDER BY created_at DESC LIMIT 1", "options": {}}, PG, alwaysOutputData=True, executeOnce=True),
    node("Render page", "n8n-nodes-base.code", 2, [660, 0], {"jsCode": INBOX_HTML, "mode": "runOnceForAllItems"}),
    node("Respond", "n8n-nodes-base.respondToWebhook", 1.5, [880, 0], {
        "respondWith": "text", "responseBody": "={{ $json.html }}",
        "options": {"responseHeaders": {"entries": [{"name": "content-type", "value": "text/html; charset=utf-8"}, {"name": "cache-control", "value": "no-store"}]}}}),
]
inbox_conn = main_conn("GET /webhook/inbox", "Tickets", "Latest digest", "Render page", "Respond")

# ---------------------------------------------------------------------------------------------------------------
# 3. Ops digest: schedule (and callable as a sub-workflow) -> agent with read-only k8s/cloud tools -> store
# ---------------------------------------------------------------------------------------------------------------
# Bounded on purpose: the first version let the agent explore (8 rounds, context 3k -> 9k tokens, ~45k tokens per run,
# most of the hub's hourly budget). A fixed checklist with small limits keeps one digest at a few thousand tokens.
DIGEST_SYSTEM = (
    "You are the on-call assistant of a small platform team. " + ONE_TOOL_PER_STEP +
    "Make exactly these read-only calls and no others: ops-k8s_list_pods for namespace n8n, then for demo-apps; "
    "ops-k8s_recent_events for namespace n8n with limit 5; ops-cloud_recent_error_logs with minutes 60 and limit 5. "
    "Then write a digest for the team chat: a one-line verdict first (OK / ATTENTION), then at most 5 bullets with "
    "numbers, then 'Next:' with one suggested action if anything needs one. Plain text, no tables."
)
digest_nodes = [
    node("Every 12 hours", "n8n-nodes-base.scheduleTrigger", 1.4, [0, -100], {"rule": {"interval": [{"field": "hours", "hoursInterval": 12, "triggerAtMinute": 5}]}}),
    node("Called as a tool", "n8n-nodes-base.executeWorkflowTrigger", 1.3, [0, 100], {"inputSource": "passthrough"}),
    node("Ops agent", "@n8n/n8n-nodes-langchain.agent", 3.1, [260, 0], {
        "promptType": "define", "text": "=Write the ops digest for {{ $now.setZone('Asia/Kolkata').toFormat('dd LLL HH:mm') }} IST.",
        "options": {"systemMessage": DIGEST_SYSTEM, "maxIterations": 8, "enableStreaming": False}}),
    llm("LLM door · gemini-3.5-flash", "gemini-3.5-flash", [200, 220]),
    mcp_tools("MCP gateway · k8s + cloud (read)", [380, 220], READ_OPS_TOOLS),
    node("Store digest", "n8n-nodes-base.postgres", 2.8, [560, 0], {
        "operation": "executeQuery", "query": "INSERT INTO hub.digests (body) VALUES ($1) RETURNING id, body, created_at",
        "options": {"queryReplacement": "={{ [$json.output] }}"}}, PG),
]
digest_conn = merge(main_conn("Every 12 hours", "Ops agent", "Store digest"), main_conn("Called as a tool", "Ops agent"))
ai_conn(digest_conn, "LLM door · gemini-3.5-flash", "Ops agent", "ai_languageModel")
ai_conn(digest_conn, "MCP gateway · k8s + cloud (read)", "Ops agent", "ai_tool")

# ---------------------------------------------------------------------------------------------------------------
# 4. Tickets sub-workflow (tool): open tickets summary
# ---------------------------------------------------------------------------------------------------------------
tickets_nodes = [
    node("Called as a tool", "n8n-nodes-base.executeWorkflowTrigger", 1.3, [0, 0], {"inputSource": "passthrough"}),
    node("Open tickets", "n8n-nodes-base.postgres", 2.8, [220, 0], {
        "operation": "executeQuery",
        "query": "SELECT ticket_id, order_id, category, urgency, status, summary, created_at FROM hub.tickets WHERE status IN ('triage','awaiting_approval') ORDER BY created_at DESC LIMIT 20",
        "options": {}}, PG, alwaysOutputData=True),
    node("As text", "n8n-nodes-base.code", 2, [440, 0], {"mode": "runOnceForAllItems", "jsCode": r"""const rows = $input.all().map(i => i.json).filter(r => r.ticket_id);
const lines = rows.map(r => `${r.ticket_id} · order #${r.order_id} · ${r.category}/${r.urgency} · ${r.status} · ${r.summary || ''}`);
return [{ json: { open: rows.length, tickets: lines.join('\n') || 'no open tickets', inbox: 'https://n8n.jainosoft.com/webhook/inbox' } }];"""}),
]
tickets_conn = main_conn("Called as a tool", "Open tickets", "As text")

# ---------------------------------------------------------------------------------------------------------------
# 5. n8n as an MCP server: the hub's workflows as tools, registered behind the platform MCP gateway (project 1)
# ---------------------------------------------------------------------------------------------------------------
mcp_nodes = [
    note("About", [-260, -240], "## n8n as an MCP server\nThe platform MCP gateway (project 1) registers this endpoint as target `hub`; ops-chat and Claude Code see "
         "`hub_open_support_tickets` and `hub_run_ops_digest` next to the other tools, under the caller's Keycloak role and audit. "
         "Only the gateway can reach it: a header token from Secret Manager, and the tunnel blocks /mcp on the public hostname.", 520, 200, 5),
    node("MCP Server Trigger", "@n8n/n8n-nodes-langchain.mcpTrigger", 2.1, [0, 0], {"authentication": "headerAuth", "path": "hub"}, MCP_HDR, webhookId="hub-mcp"),
    node("open_support_tickets", "@n8n/n8n-nodes-langchain.toolWorkflow", 2.2, [-120, 220], {
        "description": "List the support tickets that are still in triage or waiting for a human approval, with order number, category, urgency and a one-line summary. Also returns the inbox URL.",
        "source": "database", "workflowId": {"__rl": True, "mode": "id", "value": WF["tickets"]},
        "workflowInputs": {"mappingMode": "defineBelow", "value": {}, "matchingColumns": [], "schema": [], "attemptToConvertTypes": False, "convertFieldsToString": False}}),
    node("run_ops_digest", "@n8n/n8n-nodes-langchain.toolWorkflow", 2.2, [120, 220], {
        "description": "Run the ops digest now: checks pods (namespaces n8n, demo-apps), recent Kubernetes events and Cloud Logging errors through the read-only platform tools and returns a short verdict with bullets. Takes about 30-60 seconds.",
        "source": "database", "workflowId": {"__rl": True, "mode": "id", "value": WF["digest"]},
        "workflowInputs": {"mappingMode": "defineBelow", "value": {}, "matchingColumns": [], "schema": [], "attemptToConvertTypes": False, "convertFieldsToString": False}}),
]
mcp_conn = {}
ai_conn(mcp_conn, "open_support_tickets", "MCP Server Trigger", "ai_tool")
ai_conn(mcp_conn, "run_ops_digest", "MCP Server Trigger", "ai_tool")

WORKFLOWS = {
    "triage": workflow("triage", "Support triage (human in the loop)", triage_nodes, triage_conn),
    "inbox": workflow("inbox", "Support inbox page", inbox_nodes, inbox_conn),
    "digest": workflow("digest", "Ops digest (scheduled + tool)", digest_nodes, digest_conn),
    "tickets": workflow("tickets", "Tool: open support tickets", tickets_nodes, tickets_conn),
    "mcp": workflow("mcp", "Hub MCP server (tools for the platform)", mcp_nodes, mcp_conn),
}

if __name__ == "__main__":
    out = HERE / "export"
    out.mkdir(exist_ok=True)
    for k, wf in WORKFLOWS.items():
        (out / f"{k}.json").write_text(json.dumps(wf, indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", ", ".join(f"{k}.json" for k in WORKFLOWS), "->", out)
