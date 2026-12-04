-- One-time migration for per-prompt LLM usage reporting.
-- Run this in the Supabase SQL Editor. The application uses the service-role key server-side;
-- the table has RLS enabled and no client-facing policies, so browser clients cannot read/write it.

create table if not exists public.prompt_usage (
  request_id uuid primary key,
  owner_id uuid not null references public.app_users(id) on delete cascade,
  conversation_id uuid not null references public.conversations(id) on delete cascade,
  total_calls integer not null default 0,
  input_tokens bigint not null default 0,
  output_tokens bigint not null default 0,
  reasoning_tokens bigint not null default 0,
  tokens_complete boolean not null default false,
  reasoning_tokens_complete boolean not null default false,
  search_count integer not null default 0,
  rewrite_attempts integer not null default 0,
  fallback_used boolean not null default false,
  elapsed_ms bigint not null default 0,
  report_json jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_prompt_usage_owner_conversation_created
  on public.prompt_usage (owner_id, conversation_id, created_at desc);

alter table public.prompt_usage enable row level security;
