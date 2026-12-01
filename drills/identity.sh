#!/usr/bin/env bash
# Who is n8n on the platform? The sidecar's state, the claims of the JWT it mints, and the last calls the two gateways
# logged for that subject.
set -uo pipefail
CTX="${CTX:-gke_bj-ai-platform_us-central1_ai-platform}"
k() { kubectl --context "$CTX" "$@"; }
echo "# sidecar in the main pod (127.0.0.1 only)"
k -n n8n exec deploy/n8n-main -c platform-auth -- python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8099/healthz').read().decode())"
echo "# claims of the token it presents (minted with the client-credentials grant of client n8n)"
k -n n8n exec deploy/n8n-main -c platform-auth -- python -c "
import os, json, base64, httpx
t = httpx.post(os.environ['ISSUER'] + '/protocol/openid-connect/token', data={'grant_type': 'client_credentials', 'client_id': 'n8n', 'client_secret': os.environ['CLIENT_SECRET']}).json()['access_token']
p = t.split('.')[1]; p += '=' * (-len(p) % 4); c = json.loads(base64.urlsafe_b64decode(p))
print(json.dumps({k: c[k] for k in ('iss', 'azp', 'preferred_username', 'aud')} | {'roles': [r for r in c['realm_access']['roles'] if r.startswith('mcp-')], 'lifetime_s': c['exp'] - c['iat']}, indent=1))"
SUB="$(k -n n8n exec deploy/n8n-main -c platform-auth -- python -c "
import os, json, base64, httpx
t = httpx.post(os.environ['ISSUER'] + '/protocol/openid-connect/token', data={'grant_type': 'client_credentials', 'client_id': 'n8n', 'client_secret': os.environ['CLIENT_SECRET']}).json()['access_token']
p = t.split('.')[1]; p += '=' * (-len(p) % 4); print(json.loads(base64.urlsafe_b64decode(p))['sub'])")"
echo "# LLM door (project 2): last calls by this subject"
k -n llm logs deploy/llm-gateway --since="${SINCE:-30m}" | "${PY:-python3}" -c "
import sys, json
rows = []
for l in sys.stdin:
    try: j = json.loads(l)
    except Exception: continue
    if j.get('listener') == 'front' and j.get('jwt.sub') == '$SUB':
        rows.append(f\"{j['time'][11:19]}  {j.get('http.status')}  {j.get('gen_ai.request.model','').replace('google/','')} -> {j.get('gen_ai.response.model')}  {j.get('gen_ai.usage.input_tokens')}+{j.get('gen_ai.usage.output_tokens')} tokens  {j.get('duration')}\")
print('\n'.join(rows[-6:]) or '(none)')"
echo "# MCP gateway (project 1): tool calls by this subject"
k -n mcp logs deploy/agentgateway --since="${SINCE:-30m}" | "${PY:-python3}" -c "
import sys, json
rows = []
for l in sys.stdin:
    try: j = json.loads(l)
    except Exception: continue
    if j.get('jwt.sub') == '$SUB' and j.get('mcp.method.name') == 'tools/call':
        rows.append(f\"{j['time'][11:19]}  {j.get('mcp.target','')}/{j.get('gen_ai.tool.name','')}  {j.get('http.status')}  {j.get('duration')}\")
print('\n'.join(rows[-4:]) or '(none)')"
echo "# presidio decisions for this subject"
k -n llm logs deploy/presidio-guard --since="${SINCE:-30m}" | grep "\"$SUB\"" | "${PY:-python3}" -c "
import sys, json, collections
c = collections.Counter(json.loads(l)['decision'] + '/' + json.loads(l)['phase'] for l in sys.stdin if l.startswith('{'))
print(dict(c))"
