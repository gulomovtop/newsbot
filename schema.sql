-- Supabase PostgreSQL schema for Admin-Only AI News & Channel Scheduler Telegram Bot
-- Run this script in the Supabase SQL Editor before starting the bot.

create extension if not exists pgcrypto;

-- 1. Telegram channels where the bot is an admin with posting rights
create table if not exists public.channels (
    id bigint primary key,
    title text not null,
    username text,
    created_at timestamptz not null default now()
);

-- 2. Saved RSS news sources grouped by category
create table if not exists public.sources (
    id uuid primary key default gen_random_uuid(),
    category text not null,
    name text not null,
    rss_url text not null unique,
    created_at timestamptz not null default now()
);

create index if not exists idx_sources_category_lower
    on public.sources (lower(category));

-- 3. Scheduled and historical posts
create table if not exists public.scheduled_posts (
    id uuid primary key default gen_random_uuid(),
    channel_id bigint not null references public.channels(id) on delete cascade,
    content text not null,
    source_url text not null,
    language text not null check (language in ('uz', 'en')),
    scheduled_at timestamptz not null,
    status text not null default 'pending' check (status in ('pending', 'sent', 'failed', 'cancelled')),
    created_at timestamptz not null default now()
);

create index if not exists idx_scheduled_posts_pending_due
    on public.scheduled_posts (scheduled_at)
    where status = 'pending';

-- 4. Deduplication table for already scheduled/posted news URLs
create table if not exists public.posted_urls (
    url text primary key,
    title text not null,
    posted_at timestamptz not null default now()
);

-- 5. Key-value bot settings (e.g. default_language = 'uz' | 'en')
create table if not exists public.settings (
    key text primary key,
    value text not null
);

insert into public.settings (key, value)
values ('default_language', 'uz')
on conflict (key) do nothing;

-- Security: Enable Row Level Security with no public/anon policies.
-- The bot connects with SUPABASE_KEY (service_role key), which bypasses RLS safely on the backend.
alter table public.channels enable row level security;
alter table public.sources enable row level security;
alter table public.scheduled_posts enable row level security;
alter table public.posted_urls enable row level security;
alter table public.settings enable row level security;
