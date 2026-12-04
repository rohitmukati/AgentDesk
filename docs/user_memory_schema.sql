-- One-time migration for long-term USER memory (preferences and facts that apply in every chat).
-- Run this in the Supabase SQL Editor. The application uses the service-role key server-side;
-- the table has RLS enabled and no client-facing policies, so browser clients cannot read/write it.

create table if not exists public.user_memories (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.app_users(id) on delete cascade,
  content text not null check (char_length(content) between 3 and 240),
  created_at timestamptz not null default now()
);

create index if not exists idx_user_memories_owner_created
  on public.user_memories (owner_id, created_at);

alter table public.user_memories enable row level security;
