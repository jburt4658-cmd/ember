-- EMBER developer portal: Supabase database and storage.
--
-- Run this once in your Supabase project: SQL Editor > New query > paste > Run.
-- Then make yourself the admin (after signing up on the portal):
--   update public.profiles set is_admin = true, approved = true
--   where id = (select id from auth.users where email = 'you@example.com');
--
-- Developers never touch tables directly: everything goes through the
-- functions below, which check who's asking. Row-level security lets each
-- developer see only their own games and submissions (admins see everything).
-- The GitHub workflow (devportal.yml) uses the service key, which bypasses this.

-- ------------------------------------------------------------------ tables --
create table if not exists public.profiles (
  id          uuid primary key references auth.users on delete cascade,
  email       text not null default '',
  studio      text not null default '',
  approved    boolean not null default false,   -- an admin lets them submit
  is_admin    boolean not null default false,
  created_at  timestamptz not null default now()
);

create table if not exists public.games (
  id          text primary key check (id ~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$'),
  owner       uuid references public.profiles(id),  -- null: reserved for EMBER
  created_at  timestamptz not null default now()
);

create table if not exists public.submissions (
  id          uuid primary key default gen_random_uuid(),
  developer   uuid not null references public.profiles(id),
  game_id     text not null references public.games(id),
  title       text not null,
  version     text not null,
  runtime     text not null,
  price       text not null default '',
  note        text not null default '',
  size        bigint not null default 0,
  parts       int not null default 0,
  wrapped_key text not null,
  status      text not null default 'uploading' check (status in
              ('uploading', 'uploaded', 'checking', 'passed', 'warn', 'failed',
               'approved', 'rejected', 'published', 'error')),
  report      jsonb,
  review_note text not null default '',
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index if not exists submissions_status on public.submissions (status);

-- Games already in the EMBER Store can't be claimed by developers.
insert into public.games (id, owner) values ('ember-dash', null), ('lantern-drift', null), ('retro', null)
  on conflict do nothing;

-- New accounts get a profile automatically.
create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email, studio)
  values (new.id, coalesce(new.email, ''), coalesce(new.raw_user_meta_data->>'studio', ''))
  on conflict do nothing;
  return new;
end $$;
drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

-- ---------------------------------------------------------------- security --
create or replace function public.is_admin() returns boolean
language sql security definer stable set search_path = public as $$
  select coalesce((select is_admin from public.profiles where id = auth.uid()), false)
$$;

alter table public.profiles enable row level security;
alter table public.games enable row level security;
alter table public.submissions enable row level security;

drop policy if exists "profiles: own or admin" on public.profiles;
create policy "profiles: own or admin" on public.profiles for select
  using (id = auth.uid() or public.is_admin());
drop policy if exists "games: own or admin" on public.games;
create policy "games: own or admin" on public.games for select
  using (owner = auth.uid() or public.is_admin());
drop policy if exists "submissions: own or admin" on public.submissions;
create policy "submissions: own or admin" on public.submissions for select
  using (developer = auth.uid() or public.is_admin());
-- No insert/update/delete policies: changes only through the functions below.

-- --------------------------------------------------------------- functions --
create or replace function public.set_studio(p_studio text) returns void
language sql security definer set search_path = public as $$
  update public.profiles set studio = left(p_studio, 80) where id = auth.uid()
$$;

create or replace function public.start_submission(
  p_game text, p_title text, p_version text, p_runtime text, p_price text,
  p_note text, p_size bigint, p_wrapped_key text) returns uuid
language plpgsql security definer set search_path = public as $$
declare
  v_owner uuid;
  v_id uuid;
begin
  if not coalesce((select approved from public.profiles where id = auth.uid()), false) then
    raise exception 'Your developer account hasn''t been approved yet';
  end if;
  if p_game !~ '^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$' then
    raise exception 'The game id can only use letters, numbers, . _ and -';
  end if;
  if p_runtime not in ('python', 'exec', 'libretro') then
    raise exception 'runtime must be python, exec or libretro';
  end if;
  if p_price <> '' and (p_price !~ '^[0-9]+(\.[0-9]{1,2})?$' or p_price::numeric <= 0) then
    raise exception 'Price must be a number like 4.99';
  end if;
  if (select count(*) from public.submissions where developer = auth.uid()
      and created_at > now() - interval '1 day') >= 20 then
    raise exception 'Too many submissions today: try again tomorrow';
  end if;
  insert into public.games (id, owner) values (p_game, auth.uid()) on conflict (id) do nothing;
  select owner into v_owner from public.games where id = p_game;
  if v_owner is distinct from auth.uid() then
    raise exception 'The game id "%" belongs to someone else: choose another id', p_game;
  end if;
  insert into public.submissions (developer, game_id, title, version, runtime, price, note, size, wrapped_key)
  values (auth.uid(), p_game, left(p_title, 100), left(p_version, 32), p_runtime, p_price,
          left(p_note, 500), p_size, p_wrapped_key)
  returning id into v_id;
  return v_id;
end $$;

create or replace function public.finish_upload(p_id uuid, p_parts int) returns void
language plpgsql security definer set search_path = public as $$
begin
  update public.submissions set status = 'uploaded', parts = p_parts, updated_at = now()
  where id = p_id and developer = auth.uid() and status = 'uploading';
  if not found then raise exception 'That submission can''t be finished'; end if;
end $$;

create or replace function public.withdraw_submission(p_id uuid) returns void
language plpgsql security definer set search_path = public as $$
begin
  update public.submissions set status = 'rejected', review_note = 'Withdrawn by the developer', updated_at = now()
  where id = p_id and developer = auth.uid() and status not in ('approved', 'published');
end $$;

create or replace function public.review_submission(p_id uuid, p_approve boolean, p_note text) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not public.is_admin() then raise exception 'Admins only'; end if;
  update public.submissions
     set status = case when p_approve then 'approved' else 'rejected' end,
         review_note = left(coalesce(p_note, ''), 500), updated_at = now()
   where id = p_id and status in ('passed', 'warn', 'failed', 'error')
     and (not p_approve or status in ('passed', 'warn'));
  if not found then raise exception 'That submission can''t be reviewed now'; end if;
end $$;

create or replace function public.approve_developer(p_dev uuid, p_ok boolean) returns void
language plpgsql security definer set search_path = public as $$
begin
  if not public.is_admin() then raise exception 'Admins only'; end if;
  update public.profiles set approved = p_ok where id = p_dev;
end $$;

-- ----------------------------------------------------------------- storage --
-- Private bucket for uploads (encrypted parts of up to 8 MB each).
insert into storage.buckets (id, name, public, file_size_limit)
values ('submissions', 'submissions', false, 16777216)
on conflict (id) do nothing;

-- A developer can upload only into a folder named after their own submission
-- that's still uploading.
drop policy if exists "submissions: upload own parts" on storage.objects;
create policy "submissions: upload own parts" on storage.objects for insert to authenticated
  with check (
    bucket_id = 'submissions'
    and (storage.foldername(name))[1] in (
      select id::text from public.submissions where developer = auth.uid() and status = 'uploading')
  );
