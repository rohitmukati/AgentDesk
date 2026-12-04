-- MCP connectors: remote MCP servers a user adds in Settings. Run once in the Supabase SQL editor.
-- (If you already ran an earlier version of this file, run docs/mcp_connectors_migration_001.sql instead.)
-- Tokens are stored encrypted (Fernet, app/core/crypto.py), never in plain text.
create table if not exists public.mcp_connectors (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null,
  scope text not null default 'user' check (scope in ('user')),   -- 'workspace' / 'org' can be added later
  name text not null check (char_length(name) between 1 and 60),
  server_url text not null,
  auth_type text not null default 'none' check (auth_type in ('none', 'bearer', 'oauth')),
  encrypted_token text,
  token_hint text,
  encrypted_oauth text,                 -- OAuth tokens + client info (encrypted JSON)
  oauth_client_id text,                 -- optional pre-registered OAuth client
  encrypted_client_secret text,
  needs_reauth boolean not null default false,
  has_resources boolean not null default false,   -- the server also exposes MCP resources (documents/data)
  enabled boolean not null default true,
  tools_cache jsonb not null default '[]'::jsonb,        -- [{name, description, input_schema, read_only}]
  tool_overrides jsonb not null default '{}'::jsonb,     -- {"tool_name": true|false}; missing = enabled only if read-only
  tool_approvals jsonb not null default '{}'::jsonb,     -- {"tool_name": "always"}; other write tools ask before every call
  last_tested_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (owner_id, name)
);
create index if not exists idx_mcp_connectors_owner on public.mcp_connectors (owner_id);

-- Short-lived OAuth sign-in state (single use, 10 minutes). Only the hash of the state is stored.
create table if not exists public.mcp_oauth_states (
  state_hash text primary key,
  owner_id uuid not null,
  connector_id uuid not null references public.mcp_connectors(id) on delete cascade,
  encrypted_payload text not null,
  expires_at timestamptz not null
);

-- Pending/decided approvals for tool calls that can change data (the chat shows Allow once / Always / Deny).
create table if not exists public.mcp_approvals (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null,
  connector_id uuid not null references public.mcp_connectors(id) on delete cascade,
  tool text not null,
  args_preview text not null default '',
  status text not null default 'pending' check (status in ('pending', 'allowed', 'always', 'denied', 'expired')),
  created_at timestamptz not null default now(),
  expires_at timestamptz not null
);
create index if not exists idx_mcp_approvals_owner on public.mcp_approvals (owner_id, status);
alter table public.mcp_approvals enable row level security;

-- Durable audit trail of connector calls: argument NAMES only, never values or results.
create table if not exists public.mcp_audit (
  id bigint generated always as identity primary key,
  owner_id uuid not null,
  connector_id uuid not null,
  tool text not null,
  arg_names jsonb not null default '[]'::jsonb,
  ok boolean not null,
  duration_ms integer not null default 0,
  created_at timestamptz not null default now()
);
create index if not exists idx_mcp_audit_owner on public.mcp_audit (owner_id, created_at desc);
alter table public.mcp_audit enable row level security;

-- The backend uses the service-role key and always filters by owner_id. RLS blocks any direct client access.
alter table public.mcp_connectors enable row level security;
alter table public.mcp_oauth_states enable row level security;
