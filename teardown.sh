#!/usr/bin/env bash
# Remove the n8n hub only: namespace n8n, the hub's database and roles, the Keycloak client, the log sink; then
# re-render project 1's gateway without the `hub` target. The shared cluster, Keycloak, Postgres and the other projects stay.
set -euo pipefail
cd "$(dirname "$0")"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
PROJECT_ID="$(tfv project_id)"; REGION="$(tfv region)"
CTX="gke_${PROJECT_ID}_${REGION}_ai-platform"
k() { kubectl --context "$CTX" "$@"; }
J="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID")"
sec() { printf '%s' "$J" | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"; }

echo "== namespace n8n"; k delete namespace n8n --ignore-not-found --wait=true
echo "== project 1 gateway without the hub target"; (cd "${P1_DIR:-../09-mcp-gateway}" && HUB_MCP_TOKEN= ./deploy.sh gateway) || true
echo "== database n8n + roles"
printf 'DROP DATABASE IF EXISTS n8n WITH (FORCE);\nDROP ROLE IF EXISTS hub;\nDROP ROLE IF EXISTS n8n;\n' \
  | k -n mcp exec -i postgres-0 -- env PGPASSWORD="$(sec POSTGRES_PASSWORD)" psql -U postgres -q
echo "== keycloak client n8n"
POD="$(k -n mcp get pod -l app=keycloak -o jsonpath='{.items[0].metadata.name}')"
k -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh config credentials --server http://localhost:8080 --realm master --user admin --password "$(sec KC_ADMIN_PASSWORD)" >/dev/null
ID="$(k -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh get clients -r mcp -q clientId=n8n --fields id --format csv --noquotes | tr -d '\r' | head -1)"
[ -n "$ID" ] && k -n mcp exec "$POD" -- /opt/keycloak/bin/kcadm.sh delete "clients/$ID" -r mcp || true
echo "== terraform (log sink)"; terraform -chdir=terraform destroy -input=false -auto-approve | tail -1
echo "the tunnel route n8n.<domain> stays in project 1's config (it answers 502 until the hub is back)"
