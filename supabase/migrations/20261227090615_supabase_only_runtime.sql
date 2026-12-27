-- Supabase is the only application persistence backend. All runtime tables are owner scoped.
begin;
create role testatlas_app nologin nosuperuser nocreatedb nocreaterole noinherit nobypassrls;
grant testatlas_app to postgres;
grant usage on schema public to testatlas_app;
CREATE TABLE run_plans (id TEXT, created_at TEXT NOT NULL, payload TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,id), check ((payload::jsonb ->> 'run_id') = id));
CREATE TABLE preflights (id TEXT, run_id TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,id));
CREATE TABLE evidence_storage_policy (slot INTEGER CHECK(slot=1), limit_bytes BIGINT NOT NULL CHECK(limit_bytes>0), revision BIGINT NOT NULL CHECK(revision>=0), owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,slot));
CREATE TABLE sandbox_bindings (attempt_id TEXT, daemon_id TEXT NOT NULL, not_before TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,attempt_id));
CREATE TABLE reconciliations (attempt_id TEXT, payload TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,attempt_id));
CREATE TABLE queue_worker_contacts (worker_id TEXT, last_seen TEXT NOT NULL, attempt_id TEXT, stopped INTEGER NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,worker_id));
CREATE TABLE execution_jobs (id TEXT, run_id TEXT NOT NULL, commit_sha TEXT NOT NULL, plan_sha256 TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL, attempt_id TEXT, cancel_requested INTEGER NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,id));
CREATE TABLE worker_lease (slot INTEGER, owner TEXT, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,slot));
CREATE TABLE executions (id TEXT, run_id TEXT NOT NULL, created_at TEXT NOT NULL, payload TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,id));
CREATE TABLE evidence (attempt_id TEXT NOT NULL, artifact_id TEXT NOT NULL, content BYTEA NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,attempt_id,artifact_id));
CREATE TABLE evidence_retention_clocks (attempt_id TEXT, saved_at TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,attempt_id));
CREATE TABLE evidence_purges (attempt_id TEXT, payload TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,attempt_id));
CREATE TABLE source_analysis (run_id TEXT, payload TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,run_id));
CREATE TABLE source_proposals (run_id TEXT, payload TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,run_id));
CREATE TABLE failure_rankings (run_id TEXT NOT NULL, attempt_id TEXT, payload TEXT NOT NULL, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,attempt_id));
CREATE TABLE artifact_links (link_id TEXT, run_id TEXT NOT NULL, attempt_id TEXT NOT NULL, artifact_id TEXT NOT NULL, claims_sha256 TEXT NOT NULL, issued_at BIGINT NOT NULL, expires_at BIGINT NOT NULL, revoked_at BIGINT, owner_id uuid not null default nullif(current_setting('testatlas.owner_id',true),'')::uuid references auth.users(id) on delete restrict, PRIMARY KEY(owner_id,link_id));
CREATE INDEX run_plan_order ON run_plans(owner_id,created_at DESC,id DESC);
CREATE UNIQUE INDEX one_active_preflight ON preflights(owner_id,status) WHERE status = 'running';
CREATE INDEX preflight_runs ON preflights(owner_id,run_id, created_at);
CREATE UNIQUE INDEX one_pending_job_per_run ON execution_jobs(owner_id,run_id) WHERE status IN ('queued','running');
CREATE INDEX execution_job_order ON execution_jobs(owner_id,status,created_at,id);
CREATE INDEX execution_history ON executions(owner_id,run_id, created_at, id);
CREATE INDEX artifact_links_scope ON artifact_links(owner_id,run_id,attempt_id,artifact_id,issued_at,link_id);
CREATE UNIQUE INDEX execution_job_attempt ON execution_jobs(owner_id,attempt_id);
alter table public.run_plans enable row level security;
alter table public.run_plans force row level security;
revoke all on public.run_plans from public,anon,authenticated;
grant select,insert,update,delete on public.run_plans to testatlas_app;
create policy backend_owner on public.run_plans to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.preflights enable row level security;
alter table public.preflights force row level security;
revoke all on public.preflights from public,anon,authenticated;
grant select,insert,update,delete on public.preflights to testatlas_app;
create policy backend_owner on public.preflights to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.evidence_storage_policy enable row level security;
alter table public.evidence_storage_policy force row level security;
revoke all on public.evidence_storage_policy from public,anon,authenticated;
grant select,insert,update,delete on public.evidence_storage_policy to testatlas_app;
create policy backend_owner on public.evidence_storage_policy to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.sandbox_bindings enable row level security;
alter table public.sandbox_bindings force row level security;
revoke all on public.sandbox_bindings from public,anon,authenticated;
grant select,insert,update,delete on public.sandbox_bindings to testatlas_app;
create policy backend_owner on public.sandbox_bindings to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.reconciliations enable row level security;
alter table public.reconciliations force row level security;
revoke all on public.reconciliations from public,anon,authenticated;
grant select,insert,update,delete on public.reconciliations to testatlas_app;
create policy backend_owner on public.reconciliations to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.queue_worker_contacts enable row level security;
alter table public.queue_worker_contacts force row level security;
revoke all on public.queue_worker_contacts from public,anon,authenticated;
grant select,insert,update,delete on public.queue_worker_contacts to testatlas_app;
create policy backend_owner on public.queue_worker_contacts to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.execution_jobs enable row level security;
alter table public.execution_jobs force row level security;
revoke all on public.execution_jobs from public,anon,authenticated;
grant select,insert,update,delete on public.execution_jobs to testatlas_app;
create policy backend_owner on public.execution_jobs to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.worker_lease enable row level security;
alter table public.worker_lease force row level security;
revoke all on public.worker_lease from public,anon,authenticated;
grant select,insert,update,delete on public.worker_lease to testatlas_app;
create policy backend_owner on public.worker_lease to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.executions enable row level security;
alter table public.executions force row level security;
revoke all on public.executions from public,anon,authenticated;
grant select,insert,update,delete on public.executions to testatlas_app;
create policy backend_owner on public.executions to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.evidence enable row level security;
alter table public.evidence force row level security;
revoke all on public.evidence from public,anon,authenticated;
grant select,insert,update,delete on public.evidence to testatlas_app;
create policy backend_owner on public.evidence to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.evidence_retention_clocks enable row level security;
alter table public.evidence_retention_clocks force row level security;
revoke all on public.evidence_retention_clocks from public,anon,authenticated;
grant select,insert,update,delete on public.evidence_retention_clocks to testatlas_app;
create policy backend_owner on public.evidence_retention_clocks to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.evidence_purges enable row level security;
alter table public.evidence_purges force row level security;
revoke all on public.evidence_purges from public,anon,authenticated;
grant select,insert,update,delete on public.evidence_purges to testatlas_app;
create policy backend_owner on public.evidence_purges to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.source_analysis enable row level security;
alter table public.source_analysis force row level security;
revoke all on public.source_analysis from public,anon,authenticated;
grant select,insert,update,delete on public.source_analysis to testatlas_app;
create policy backend_owner on public.source_analysis to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.source_proposals enable row level security;
alter table public.source_proposals force row level security;
revoke all on public.source_proposals from public,anon,authenticated;
grant select,insert,update,delete on public.source_proposals to testatlas_app;
create policy backend_owner on public.source_proposals to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.failure_rankings enable row level security;
alter table public.failure_rankings force row level security;
revoke all on public.failure_rankings from public,anon,authenticated;
grant select,insert,update,delete on public.failure_rankings to testatlas_app;
create policy backend_owner on public.failure_rankings to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
alter table public.artifact_links enable row level security;
alter table public.artifact_links force row level security;
revoke all on public.artifact_links from public,anon,authenticated;
grant select,insert,update,delete on public.artifact_links to testatlas_app;
create policy backend_owner on public.artifact_links to testatlas_app
using (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid)
with check (owner_id = nullif(current_setting('testatlas.owner_id',true),'')::uuid);
INSERT INTO public.run_plans (id,created_at,payload,owner_id)
SELECT id::text,payload ->> 'created_at',payload::text,owner_id FROM public.testatlas_runs;
-- Compatibility with the initial foundation's read-only Data API contract.
-- Runtime writes go only through the owner-scoped backend role.
DROP TABLE public.testatlas_runs;
CREATE VIEW public.testatlas_runs WITH (security_invoker=true) AS
SELECT id::uuid AS id,owner_id,created_at::timestamptz AS created_at,payload::jsonb AS payload
FROM public.run_plans;
grant select on public.testatlas_runs to authenticated;
grant select on public.run_plans to authenticated;
create policy client_run_read on public.run_plans for select to authenticated
using ((select auth.uid())=owner_id);
commit;
