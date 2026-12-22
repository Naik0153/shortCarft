-- ShortCraft Supabase PostgreSQL Schema
-- Run this inside your Supabase SQL Editor

create extension if not exists "pgcrypto";

-- 1. User Profiles & Credit Balances
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text not null unique,
  full_name text,
  plan_id text not null default 'free' check (plan_id in ('free', 'pro', 'team')),
  credits_balance integer not null default 50,
  credits_used_this_period integer not null default 0,
  period_reset_at timestamptz not null default (date_trunc('month', now()) + interval '1 month'),
  stripe_customer_id text,
  stripe_subscription_id text,
  alert_80_sent boolean not null default false,
  alert_100_sent boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- 2. Immutable Credit Transaction Ledger
create table if not exists public.credit_transactions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  amount integer not null, -- negative = deduction, positive = reload/grant/topup
  balance_after integer not null,
  action text not null, -- 'signup_grant', 'analyze_video', 'translate_captions', 'export_4k_clip', 'monthly_reset', 'stripe_upgrade', 'credit_topup'
  description text not null,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists idx_credit_tx_user_created
  on public.credit_transactions(user_id, created_at desc);

-- 3. Source Video Metadata (Original videos stored in Cloudflare R2)
create table if not exists public.videos (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  youtube_video_id text not null,
  youtube_url text not null,
  title text not null,
  channel text,
  duration numeric,
  license text,
  is_creative_commons boolean not null default false,
  r2_original_key text,
  r2_original_url text,
  r2_thumbnail_key text,
  r2_thumbnail_url text,
  created_at timestamptz not null default now()
);

-- 4. Generated Clips Metadata (4K / 1080p MP4s + Thumbnails in Cloudflare R2)
create table if not exists public.generated_clips (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(id) on delete cascade,
  video_id uuid references public.videos(id) on delete set null,
  youtube_video_id text not null,
  title text not null,
  start_sec numeric not null,
  end_sec numeric not null,
  duration_sec numeric not null,
  virality_score integer,
  resolution text not null default '4k',
  caption_language text not null default 'en',
  r2_clip_key text,
  r2_clip_url text,
  r2_thumbnail_key text,
  r2_thumbnail_url text,
  created_at timestamptz not null default now()
);

-- Row Level Security
alter table public.profiles enable row level security;
alter table public.credit_transactions enable row level security;
alter table public.videos enable row level security;
alter table public.generated_clips enable row level security;

create policy "Users can view own profile"
  on public.profiles for select using (auth.uid() = id);

create policy "Users can view own transactions"
  on public.credit_transactions for select using (auth.uid() = user_id);

create policy "Users can view own videos"
  on public.videos for select using (auth.uid() = user_id);

create policy "Users can view own clips"
  on public.generated_clips for select using (auth.uid() = user_id);

-- Automatic 50 free credits grant on Supabase Auth signup
create or replace function public.handle_new_user()
returns trigger as $$
begin
  insert into public.profiles (id, email, full_name, plan_id, credits_balance, credits_used_this_period)
  values (new.id, new.email, new.raw_user_meta_data->>'full_name', 'free', 50, 0)
  on conflict (id) do nothing;

  insert into public.credit_transactions (user_id, amount, balance_after, action, description)
  values (new.id, 50, 50, 'signup_grant', 'Welcome bonus: 50 Free credits');

  return new;
end;
$$ language plpgsql security definer;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created
  after insert on auth.users
  for each row execute procedure public.handle_new_user();
