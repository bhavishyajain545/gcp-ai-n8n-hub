"""Write the hub's n8n credentials (decrypted import format) from environment variables to stdout.

Never committed: deploy.sh pipes this into the pod and runs `n8n import:credentials`, which encrypts them with
N8N_ENCRYPTION_KEY. The LLM credential carries no real key: the platform-auth sidecar swaps it for a Keycloak JWT.
env: HUB_DB_PASSWORD, N8N_MCP_TOKEN
"""
import json
import os

creds = [
    {"id": "hubCredLlmDoor01", "name": "LLM door (platform-auth sidecar)", "type": "openAiApi",
     "data": {"apiKey": "minted-by-sidecar", "url": "http://127.0.0.1:8099/llm/v1"}},
    {"id": "hubCredPgHub0001", "name": "hub database", "type": "postgres",
     "data": {"host": "postgres.mcp.svc.cluster.local", "database": "n8n", "user": "hub", "password": os.environ["HUB_DB_PASSWORD"],
              "port": 5432, "ssl": "disable", "maxConnections": 5}},
    {"id": "hubCredMcpHdr001", "name": "hub MCP token", "type": "httpHeaderAuth",
     "data": {"name": "x-hub-token", "value": os.environ["N8N_MCP_TOKEN"]}},
]
print(json.dumps(creds))
