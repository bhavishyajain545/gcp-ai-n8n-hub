#!/usr/bin/env bash
# Create (idempotently) the confidential Keycloak client `n8n` in realm mcp: client-credentials only, its service
# account gets realm role mcp-user (read tools; destructive tools stay admin-only and behind an approval).
# usage: N8N_CLIENT_SECRET=... KC_ADMIN_PASSWORD=... ./keycloak/n8n-client.sh
set -euo pipefail
: "${N8N_CLIENT_SECRET:?}" "${KC_ADMIN_PASSWORD:?}"
KCTX="${KCTX:-$(kubectl config current-context)}"
POD="$(kubectl --context "$KCTX" -n mcp get pod -l app=keycloak -o jsonpath='{.items[0].metadata.name}')"
kc() { kubectl --context "$KCTX" -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh "$@"; }
kc config credentials --server http://localhost:8080 --realm master --user admin --password "$KC_ADMIN_PASSWORD" >/dev/null
ID="$(kc get clients -r mcp -q clientId=n8n --fields id --format csv --noquotes | tr -d '\r' | head -1)"
if [ -z "$ID" ]; then
  kc create clients -r mcp -s clientId=n8n -s enabled=true -s publicClient=false -s "secret=$N8N_CLIENT_SECRET" \
    -s serviceAccountsEnabled=true -s standardFlowEnabled=false -s directAccessGrantsEnabled=false \
    -s fullScopeAllowed=true -s 'description=n8n hub: workflows call the LLM door and the MCP gateway as this service account' >/dev/null
  echo "client n8n created"
else
  kc update "clients/$ID" -r mcp -s "secret=$N8N_CLIENT_SECRET" >/dev/null
  echo "client n8n exists (secret refreshed)"
fi
kc add-roles -r mcp --uusername service-account-n8n --rolename mcp-user >/dev/null 2>&1 || true
kc add-roles -r mcp --uusername service-account-n8n --rolename default-roles-mcp >/dev/null 2>&1 || true
echo "service-account-n8n roles: $(kc get-roles -r mcp --uusername service-account-n8n --effective --fields name --format csv --noquotes | tr -d '\r' | grep mcp- | tr '\n' ' ')"
