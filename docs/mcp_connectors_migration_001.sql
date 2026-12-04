-- Run this ONLY if you already created public.mcp_connectors from the first version of the schema.
alter table public.mcp_connectors drop constraint if exists mcp_connectors_auth_type_check;
alter table public.mcp_connectors add constraint mcp_connectors_auth_type_check check (auth_type in ('none', 'bearer', 'oauth'));
alter table public.mcp_connectors add column if not exists encrypted_oauth text;
alter table public.mcp_connectors add column if not exists oauth_client_id text;
alter table public.mcp_connectors add column if not exists encrypted_client_secret text;
alter table public.mcp_connectors add column if not exists needs_reauth boolean not null default false;
alter table public.mcp_connectors add column if not exists has_resources boolean not null default false;
alter table public.mcp_connectors add column if not exists tool_approvals jsonb not null default '{}'::jsonb;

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

create table if not exists public.mcp_oauth_states (
  state_hash text primary key,
  owner_id uuid not null,
  connector_id uuid not null references public.mcp_connectors(id) on delete cascade,
  encrypted_payload text not null,
  expires_at timestamptz not null
);
alter table public.mcp_oauth_states enable row level security;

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
