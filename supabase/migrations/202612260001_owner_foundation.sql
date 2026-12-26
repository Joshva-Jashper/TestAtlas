-- Staged foundation only. No legacy data import or application backend switch.
begin;

create table public.testatlas_profiles (
    user_id uuid primary key references auth.users(id) on delete restrict,
    display_name text not null default '' check (char_length(display_name) <= 100),
    created_at timestamptz not null default now()
);

create table public.testatlas_runs (
    id uuid primary key,
    owner_id uuid not null references auth.users(id) on delete restrict,
    created_at timestamptz not null,
    payload jsonb not null check (jsonb_typeof(payload) = 'object'),
    constraint run_payload_identity check (
        coalesce(payload ->> 'run_id' = id::text, false)
    )
);
create index testatlas_runs_owner_order
    on public.testatlas_runs (owner_id, created_at desc, id desc);

alter table public.testatlas_profiles enable row level security;
alter table public.testatlas_profiles force row level security;
alter table public.testatlas_runs enable row level security;
alter table public.testatlas_runs force row level security;

revoke all on public.testatlas_profiles from public, anon, authenticated;
revoke all on public.testatlas_runs from public, anon, authenticated;

-- Profiles contain display data only, never authorization roles or credentials.
grant select on public.testatlas_profiles to authenticated;
grant insert (user_id, display_name) on public.testatlas_profiles to authenticated;
grant update (display_name) on public.testatlas_profiles to authenticated;
create policy profile_read on public.testatlas_profiles for select to authenticated
    using ((select auth.uid()) = user_id);
create policy profile_create on public.testatlas_profiles for insert to authenticated
    with check ((select auth.uid()) = user_id);
create policy profile_edit on public.testatlas_profiles for update to authenticated
    using ((select auth.uid()) = user_id)
    with check ((select auth.uid()) = user_id);

-- User clients can read their runs; only the future trusted API importer creates them.
-- No client write grant: a client cannot forge saved outcomes or change ownership.
grant select on public.testatlas_runs to authenticated;
create policy run_read on public.testatlas_runs for select to authenticated
    using ((select auth.uid()) = owner_id);

commit;
