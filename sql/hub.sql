-- n8n keeps its own state in database n8n (owner role n8n). The hub's business tables live in schema hub of the
-- same database, owned by role hub, which is all the workflows' Postgres credential can touch.
-- psql -v n8n_pw=... -v hub_pw=...   (run as the postgres superuser, idempotent)
SELECT 'CREATE ROLE n8n LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'n8n') \gexec
SELECT 'CREATE ROLE hub LOGIN' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'hub') \gexec
ALTER ROLE n8n PASSWORD :'n8n_pw';
ALTER ROLE hub PASSWORD :'hub_pw';
SELECT 'CREATE DATABASE n8n OWNER n8n' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'n8n') \gexec
\connect n8n
CREATE SCHEMA IF NOT EXISTS hub AUTHORIZATION hub;
REVOKE ALL ON SCHEMA hub FROM n8n;
SET ROLE hub;
CREATE TABLE IF NOT EXISTS hub.tickets (
  ticket_id    text PRIMARY KEY,
  name         text NOT NULL,
  email        text NOT NULL,
  order_id     int,
  message      text NOT NULL,
  status       text NOT NULL DEFAULT 'triage',      -- triage -> awaiting_approval -> sent | rejected
  category     text,
  urgency      text,
  order_status text,
  summary      text,
  draft        text,                                 -- re-identified draft the reviewer sees
  model_saw    text,                                 -- what the model wrote, with placeholders
  final_reply  text,
  approve_url  text,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  decided_at   timestamptz
);
CREATE INDEX IF NOT EXISTS tickets_status ON hub.tickets (status, created_at DESC);
CREATE TABLE IF NOT EXISTS hub.digests (
  id         serial PRIMARY KEY,
  body       text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
RESET ROLE;
