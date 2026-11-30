#!/usr/bin/env bash
# n8n hub on the shared ai-platform cluster (run from WSL/Linux; projects 1 and 2 must be running).
#   ./deploy.sh              # terraform -> secrets -> db -> image -> apps -> workflows -> wire into project 1 -> smoke
#   ./deploy.sh secrets      # n8n-secrets from Secret Manager (platform-secrets), Keycloak client n8n
#   ./deploy.sh db           # database n8n, roles n8n/hub, schema hub (idempotent)
#   ./deploy.sh images [TAG] # build the platform-auth sidecar with Cloud Build
#   ./deploy.sh apps         # redis, n8n main + workers
#   ./deploy.sh workflows    # build + import workflows and credentials, publish, restart
#   ./deploy.sh wire         # project 1: tunnel hostname n8n.<domain> (/mcp blocked) + gateway target `hub`
set -euo pipefail
cd "$(dirname "$0")"
MODE="${1:-full}"
tfv() { grep -E "^$1" terraform/terraform.tfvars | cut -d'"' -f2; }
export PROJECT_ID="$(tfv project_id)" REGION="$(tfv region)" DOMAIN="$(tfv domain)"
export REGISTRY="${REGION}-docker.pkg.dev/${PROJECT_ID}/apps"
export IMAGE_TAG="$(cat .image_tag 2>/dev/null || echo v1)"
export N8N_VERSION="${N8N_VERSION:-2.49.9}"
P1="${P1_DIR:-../09-mcp-gateway}"
SUB_VARS='${PROJECT_ID} ${REGION} ${DOMAIN} ${REGISTRY} ${IMAGE_TAG} ${N8N_VERSION} ${ENV_SHA}'
CTX="gke_${PROJECT_ID}_${REGION}_ai-platform"
say() { printf '\n== %s\n' "$*"; }
k() { kubectl --context "$CTX" "$@"; }
apply_tpl() { envsubst "$SUB_VARS" < "$1" | k apply -f -; }
creds() { gcloud container clusters get-credentials ai-platform --region "$REGION" --project "$PROJECT_ID" >/dev/null 2>&1; }
secret() { printf '%s' "$SECRETS" | python3 -c "import json,sys; print(json.load(sys.stdin)['$1'])"; }

load_secrets() {
  # add any missing hub keys to platform-secrets once, then read them
  local json new
  json="$(gcloud secrets versions access latest --secret platform-secrets --project "$PROJECT_ID")"
  new="$(printf '%s' "$json" | python3 -c '
import json, sys, secrets
d = json.load(sys.stdin)
for k, f in {"N8N_CLIENT_SECRET": lambda: secrets.token_urlsafe(32), "N8N_ENCRYPTION_KEY": lambda: secrets.token_hex(32),
             "N8N_DB_PASSWORD": lambda: secrets.token_urlsafe(24), "HUB_DB_PASSWORD": lambda: secrets.token_urlsafe(24),
             "REDIS_PASSWORD": lambda: secrets.token_urlsafe(24), "N8N_OWNER_PASSWORD": lambda: "N8n-" + secrets.token_urlsafe(12) + "!7a",
             "N8N_MCP_TOKEN": lambda: secrets.token_urlsafe(32), "N8N_RUNNERS_TOKEN": lambda: secrets.token_urlsafe(32)}.items():
    d.setdefault(k, f())
print(json.dumps(d))')"
  if [ "$new" != "$json" ]; then
    printf '%s' "$new" | gcloud secrets versions add platform-secrets --project "$PROJECT_ID" --data-file=- >/dev/null
    echo "platform-secrets: added hub keys"
  fi
  SECRETS="$new"
}

secrets() {
  say "secrets: n8n-secrets + Keycloak client n8n"
  load_secrets
  k apply -f k8s/00-namespace.yaml >/dev/null
  local hash; hash="$(secret N8N_OWNER_PASSWORD | python3 -c 'import bcrypt,sys; print(bcrypt.hashpw(sys.stdin.read().strip().encode(), bcrypt.gensalt(10)).decode())')"
  k -n n8n create secret generic n8n-secrets --dry-run=client -o yaml \
    --from-literal=N8N_ENCRYPTION_KEY="$(secret N8N_ENCRYPTION_KEY)" --from-literal=N8N_DB_PASSWORD="$(secret N8N_DB_PASSWORD)" \
    --from-literal=REDIS_PASSWORD="$(secret REDIS_PASSWORD)" --from-literal=N8N_RUNNERS_TOKEN="$(secret N8N_RUNNERS_TOKEN)" \
    --from-literal=N8N_CLIENT_SECRET="$(secret N8N_CLIENT_SECRET)" --from-literal=OWNER_PASSWORD_HASH="$hash" | k apply -f - >/dev/null
  N8N_CLIENT_SECRET="$(secret N8N_CLIENT_SECRET)" KC_ADMIN_PASSWORD="$(secret KC_ADMIN_PASSWORD)" KCTX="$CTX" bash keycloak/n8n-client.sh
}

db() {
  say "db: database n8n, roles n8n + hub, schema hub"
  [ -n "${SECRETS:-}" ] || load_secrets
  k -n mcp exec -i postgres-0 -- env PGPASSWORD="$(secret POSTGRES_PASSWORD)" psql -U postgres -v ON_ERROR_STOP=1 -q \
    -v n8n_pw="$(secret N8N_DB_PASSWORD)" -v hub_pw="$(secret HUB_DB_PASSWORD)" -f - < sql/hub.sql
  echo "db ready"
}

images() {
  local TAG="${1:-v$(date -u +%m%d%H%M)}"
  say "images $TAG (Cloud Build: platform-auth sidecar)"
  gcloud builds submit --project "$PROJECT_ID" --region "$REGION" --config cloudbuild.yaml --substitutions="_TAG=${TAG},_REGION=${REGION}" . --quiet | tail -1
  echo "$TAG" > .image_tag; export IMAGE_TAG="$TAG"
}

apps() {
  say "apps: redis, n8n main + workers (n8n $N8N_VERSION, sidecar $IMAGE_TAG)"
  k apply -f k8s/00-namespace.yaml >/dev/null
  apply_tpl k8s/10-redis.yaml >/dev/null
  export ENV_SHA="$(envsubst "$SUB_VARS" < k8s/20-n8n.yaml | sha256sum | cut -c1-16)"
  apply_tpl k8s/20-n8n.yaml >/dev/null
  k -n n8n rollout status deploy/redis --timeout=5m
  k -n n8n rollout status deploy/n8n-main --timeout=10m
  k -n n8n rollout status deploy/n8n-worker --timeout=10m
}

workflows() {
  say "workflows: build, import (credentials + workflows), publish"
  [ -n "${SECRETS:-}" ] || load_secrets
  python3 workflows/build.py
  local POD; POD="$(k -n n8n get pod -l app=n8n-main -o jsonpath='{.items[0].metadata.name}')"
  HUB_DB_PASSWORD="$(secret HUB_DB_PASSWORD)" N8N_MCP_TOKEN="$(secret N8N_MCP_TOKEN)" python3 workflows/credentials.py \
    | k -n n8n exec -i "$POD" -c n8n -- sh -c 'cat > /tmp/creds.json && n8n import:credentials --input=/tmp/creds.json; rm -f /tmp/creds.json' 2>&1 | grep -iE "imported|error" || true
  k -n n8n exec "$POD" -c n8n -- rm -rf /tmp/wf
  k -n n8n cp workflows/export "$POD:/tmp/wf" -c n8n
  k -n n8n exec "$POD" -c n8n -- n8n import:workflow --separate --input=/tmp/wf 2>&1 | grep -iE "imported|error" || true
  for id in $(python3 -c "import json,glob; [print(json.load(open(f))['id']) for f in sorted(glob.glob('workflows/export/*.json'))]"); do
    k -n n8n exec "$POD" -c n8n -- n8n publish:workflow --id="$id" 2>&1 | grep -iE "publish|error" | tail -1 || true
  done
  # webhooks, forms, the schedule and the MCP trigger are registered at start: restart to pick up the published versions
  k -n n8n rollout restart deploy/n8n-main deploy/n8n-worker >/dev/null
  k -n n8n rollout status deploy/n8n-main --timeout=10m
}

wire() {
  say "wire into project 1: tunnel hostname n8n.$DOMAIN, gateway target hub"
  [ -n "${SECRETS:-}" ] || load_secrets
  (cd "$P1" && HUB_MCP_TOKEN="$(secret N8N_MCP_TOKEN)" ./deploy.sh tunnel && HUB_MCP_TOKEN="$(secret N8N_MCP_TOKEN)" ./deploy.sh gateway)
}

case "$MODE" in
  secrets) creds; secrets ;;
  db) creds; db ;;
  images) images "${2:-}" ;;
  apps) creds; apps ;;
  workflows) creds; workflows ;;
  wire) creds; wire ;;
  full)
    say "terraform"; terraform -chdir=terraform init -input=false >/dev/null; terraform -chdir=terraform apply -input=false -auto-approve | tail -1
    creds; secrets; db; images v1; apps; workflows; wire; ./smoke.sh ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac
