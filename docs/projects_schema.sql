-- One-time migration for PROJECTS (a named group of chats with shared instructions and files).
-- Run this in the Supabase SQL Editor BEFORE you start the new code. Safe to run twice ("if not exists").
-- The application uses the service-role key server-side; the projects table has RLS enabled and no client-facing
-- policies, so browser clients cannot read or write it.

create table if not exists public.projects (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.app_users(id) on delete cascade,
  name text not null check (char_length(name) between 1 and 80),
  instructions text not null default '' check (char_length(instructions) <= 8000),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists idx_projects_owner_updated on public.projects (owner_id, updated_at desc);
alter table public.projects enable row level security;

-- A chat may belong to one project. Deleting a project keeps its chats (they become ordinary chats).
alter table public.conversations
  add column if not exists project_id uuid references public.projects(id) on delete set null;
create index if not exists idx_conversations_project on public.conversations (project_id) where project_id is not null;
