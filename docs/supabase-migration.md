# Supabase application storage

Supabase PostgreSQL is the only application persistence backend. There is no local database fallback. The complete runtime migration is `supabase/migrations/20261227090615_supabase_only_runtime.sql`, following the initial owner foundation.

The schema covers plans, preflights, execution attempts, execution jobs, worker leases and contacts, sandbox bindings, cleanup reconciliations, evidence bytes, retention clocks and purge records, storage limits, source analysis, proposals, failure rankings and artifact links. User profiles remain in `testatlas_profiles`; `testatlas_runs` is a read-only compatibility view over `run_plans`.

Every runtime table has an owner UUID referencing Supabase Auth, a composite primary key containing that owner, forced row-level security and explicit grants. The trusted backend enters the non-login `testatlas_app` role and binds a verified or operator-configured UUID for each transaction. Public clients cannot write execution or evidence records. Per-owner transaction locks protect admission limits, queue transitions and retention decisions across API and worker processes.

No schema is created by application startup. Apply reviewed migrations before starting the API. The migration preserves plans from the initial staged `testatlas_runs` table in the unified store. No local database files were found in the development checkout to import; data held in another deployment must be inventoried and imported explicitly before that deployment switches over.

See [runtime setup](supabase-runtime.md) and [workspace backups](database-backup.md). Login, registration and OAuth UI remain separate release work. Schema availability does not prove a hosted application connection or successful user authentication.

The Tokyo development project has the complete migration applied: 17 public tables with forced RLS and a read-only compatibility view. Repository migration versions match the hosted history. The post-migration security advisor found no issues; owner predicates use one initialization subquery per statement. Empty-project indexes can appear as unused until real workload begins. This confirms schema provisioning, not a live app login or connection.
