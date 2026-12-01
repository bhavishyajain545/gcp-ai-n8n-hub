#!/usr/bin/env bash
# Blast radius: take the hub away and list the platform's tools as bob. With failureMode failOpen on the MCP backend
# and a 3 s connect timeout on the hub target, the other tools keep working; the hub's come back with n8n.
set -uo pipefail
CTX="${CTX:-gke_bj-ai-platform_us-central1_ai-platform}"
P1="${P1_DIR:-../09-mcp-gateway}"
k() { kubectl --context "$CTX" "$@"; }
count() { (cd "$P1/drills" && DOMAIN="${DOMAIN:-jainosoft.com}" "${PY:-python3}" -c "
import time, mcpctl
t0 = time.time(); n = [x['name'] for x in mcpctl.list_tools(mcpctl.token('bob'))]
print(f'{len(n)} tools ({sum(1 for x in n if x.startswith(\"hub_\"))} from the hub) listed in {time.time()-t0:.1f} s')"); }
echo "# hub up";   count
echo "# scale n8n-main to 0"; k -n n8n scale deploy/n8n-main --replicas=0 >/dev/null; k -n n8n wait --for=delete pod -l app=n8n-main --timeout=120s >/dev/null 2>&1
echo "# hub down"; count
echo "# scale n8n-main back to 1"; k -n n8n scale deploy/n8n-main --replicas=1 >/dev/null; k -n n8n rollout status deploy/n8n-main --timeout=5m >/dev/null; sleep 8
echo "# hub back"; count
