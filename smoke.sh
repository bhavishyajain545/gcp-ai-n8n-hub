#!/usr/bin/env bash
# Smoke test of the hub: pods, public routes (editor, form, inbox; /mcp blocked), sidecar token, the hub's MCP tools
# through the platform gateway, one LLM call through the door as service-account-n8n.
set -uo pipefail
cd "$(dirname "$0")"
DOMAIN="$(grep -E '^domain' terraform/terraform.tfvars | cut -d'"' -f2)"
CTX="gke_$(grep -E '^project_id' terraform/terraform.tfvars | cut -d'"' -f2)_us-central1_ai-platform"
k() { kubectl --context "$CTX" "$@"; }
ok=0; bad=0
check() { if eval "$2" >/dev/null 2>&1; then echo "  ok   $1"; ok=$((ok+1)); else echo "  FAIL $1"; bad=$((bad+1)); fi; }
code() { curl -s -o /dev/null -w '%{http_code}' -A smoke/1.0 --max-time 30 "$1"; }

echo "== n8n hub smoke ($DOMAIN)"
ready_pods() { k -n n8n get pods --no-headers | awk '{split($2, a, "/"); if (a[1] == a[2]) n++} END {print n+0}'; }
check "pods ready (redis, main, 2 workers)" "[ \"\$(ready_pods)\" -ge 4 ]"
check "editor https://n8n.$DOMAIN/ -> 200" "[ \"\$(code https://n8n.$DOMAIN/)\" = 200 ]"
check "support form /form/support -> 200" "[ \"\$(code https://n8n.$DOMAIN/form/support)\" = 200 ]"
check "inbox /webhook/inbox -> 200" "[ \"\$(code https://n8n.$DOMAIN/webhook/inbox)\" = 200 ]"
check "MCP endpoint not public (/mcp/hub -> 404)" "[ \"\$(code https://n8n.$DOMAIN/mcp/hub)\" = 404 ]"
check "sidecar mints a token the LLM door accepts (/v1/models)" "k -n n8n exec deploy/n8n-main -c platform-auth -- python -c \"import httpx; assert httpx.get('http://127.0.0.1:8099/llm/v1/models', timeout=30).status_code == 200\""
check "hub tools visible through the MCP gateway (bob)" "cd ../09-mcp-gateway/drills && DOMAIN=$DOMAIN python3 -c \"import mcpctl; n=[t['name'] for t in mcpctl.list_tools(mcpctl.token('bob'))]; assert 'hub_open_support_tickets' in n and 'hub_run_ops_digest' in n\""
check "workflows published (5)" "[ \"\$(k -n n8n exec deploy/n8n-main -c n8n -- n8n list:workflow 2>/dev/null | grep -c 'hubWf')\" -ge 5 ]"
echo "== $ok ok, $bad failed"
[ "$bad" -eq 0 ]
