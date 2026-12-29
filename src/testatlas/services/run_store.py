"""Supabase PostgreSQL storage for plans, execution and evidence, scoped to one trusted owner."""

import json
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.evidence_storage import (
    DEFAULT_EVIDENCE_LIMIT_BYTES,
    EvidenceStorage,
    EvidenceStorageFull,
)


class RunPlanStore:
    def __init__(self, connection_factory, owner_id: UUID) -> None:
        if not callable(connection_factory) or not isinstance(owner_id, UUID):
            raise ValueError(
                "PostgreSQL storage requires a connection factory and trusted owner UUID."
            )
        self.connection_factory = connection_factory
        self.owner_id = owner_id

    @contextmanager
    def _connect(self, *, readonly=False):
        with self.connection_factory() as db, db.transaction():
            if readonly:
                db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            db.execute("SET LOCAL ROLE testatlas_app")
            db.execute("SET LOCAL search_path = public, pg_catalog")
            db.execute("SELECT set_config('testatlas.owner_id', %s, true)", (str(self.owner_id),))
            if not readonly:
                # Serialize writes for one owner: quota admission, queue claims and reviewed
                # evidence transitions commit together across API and worker processes.
                db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (str(self.owner_id),)
                )
            yield db

    def initialize_preflights(self):
        pass

    def initialize_executions(self):
        # Schema is provisioned by migrations, never by API or worker startup.
        with self._connect() as db:
            db.execute(
                "INSERT INTO evidence_storage_policy (slot,limit_bytes,revision) "
                "VALUES (1,%s,0) ON CONFLICT (owner_id,slot) DO NOTHING",
                (DEFAULT_EVIDENCE_LIMIT_BYTES,),
            )

    def initialize_analysis(self):
        pass

    def initialize_failure_rankings(self):
        pass

    def save(self, plan: SavedRunPlan) -> None:
        if plan.created_at.utcoffset() is None:
            raise ValueError("Saved plans require aware creation times.")
        with self._connect() as db:
            db.execute(
                "INSERT INTO run_plans VALUES (%s, %s, %s)",
                (str(plan.run_id), plan.created_at.isoformat(), plan.model_dump_json()),
            )

    def get(self, run_id: UUID) -> SavedRunPlan | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT id,created_at,payload FROM run_plans WHERE id = %s", (str(run_id),)
            ).fetchone()
        if row is None:
            return None
        plan = SavedRunPlan.model_validate_json(row[2])
        if str(plan.run_id) != row[0] or plan.created_at.isoformat() != row[1]:
            raise ValueError("Saved run identity or timestamp mismatch")
        return plan

    def list_recent(self) -> list[SavedRunPlan]:
        return self.list_page()[0]

    def list_page(self, *, limit=50, before=None):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Run page limit must be 1..50")

        def decode(row):
            plan = SavedRunPlan.model_validate_json(row[2])
            if str(plan.run_id) != row[0] or plan.created_at.isoformat() != row[1]:
                raise ValueError("Saved run identity or timestamp mismatch")
            return plan

        with self._connect() as db:
            where, values = "", ()
            if before is not None:
                cursor = db.execute(
                    "SELECT id,created_at,payload FROM run_plans WHERE id=%s", (str(before),)
                ).fetchone()
                if cursor is None:
                    raise LookupError("Run cursor not found")
                decode(cursor)
                where = "WHERE created_at < %s OR (created_at = %s AND id < %s) "
                values = (cursor[1], cursor[1], cursor[0])
            rows = db.execute(
                "SELECT id,created_at,payload FROM run_plans "
                + where
                + "ORDER BY created_at DESC, id DESC LIMIT %s",
                (*values, limit + 1),
            ).fetchall()
        plans = [decode(row) for row in rows]
        return plans[:limit], plans[limit - 1].run_id if len(plans) > limit else None

    def list_reconciliations(self):
        with self._connect() as db:
            rows = db.execute(
                "SELECT payload FROM reconciliations "
                "ORDER BY (payload::jsonb #>> '{occurred_at}') DESC, attempt_id DESC LIMIT 20"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def save_preflight(self, attempt) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO preflights VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT(owner_id,id) DO UPDATE SET payload = excluded.payload, "
                "status = excluded.status",
                (
                    str(attempt.attempt_id),
                    str(attempt.run_id),
                    attempt.events[0].occurred_at.isoformat(),
                    attempt.model_dump_json(),
                    attempt.status,
                ),
            )

    def latest_preflight(self, run_id: UUID):
        from testatlas.domain.preflight import PreflightAttempt

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM preflights WHERE run_id = %s "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (str(run_id),),
            ).fetchone()
        return PreflightAttempt.model_validate_json(row[0]) if row else None

    def has_unconfirmed_cleanup(self) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM preflights WHERE status != 'running' "
                "AND (payload::jsonb #>> '{cleanup_confirmed}') = 'false' LIMIT 1"
            ).fetchone()
        return row is not None

    def artifact_purge(self, attempt_id: UUID):
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM evidence_purges WHERE attempt_id = %s", (str(attempt_id),)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def claim_worker(self, attempt_id: UUID) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO worker_lease VALUES (1, %s)", (str(attempt_id),))

    def release_worker(self, attempt_id: UUID) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM worker_lease WHERE owner = %s", (str(attempt_id),))

    def save_execution(self, attempt, artifacts=()) -> None:
        artifacts = tuple(artifacts)
        with self._connect() as db:
            if db.execute(
                "SELECT 1 FROM evidence_purges WHERE attempt_id = %s", (str(attempt.attempt_id),)
            ).fetchone():
                raise ValueError("Purged executions cannot be changed or restored.")
            incoming_bytes = sum(len(content) for _, content in artifacts)
            if incoming_bytes:
                quota = EvidenceStorage.read(db)
                if quota["used_bytes"] + incoming_bytes > quota["limit_bytes"]:
                    raise EvidenceStorageFull("evidence_storage_limit")
            db.execute(
                "INSERT INTO executions VALUES (%s, %s, %s, %s) "
                "ON CONFLICT(owner_id,id) DO UPDATE SET payload = excluded.payload",
                (
                    str(attempt.attempt_id),
                    str(attempt.run_id),
                    attempt.events[0].occurred_at.isoformat(),
                    attempt.model_dump_json(),
                ),
            )
            if attempt.status != "running":
                db.execute(
                    "INSERT INTO evidence_retention_clocks VALUES (%s, %s) "
                    "ON CONFLICT(owner_id,attempt_id) DO UPDATE SET saved_at = excluded.saved_at",
                    (str(attempt.attempt_id), datetime.now(UTC).isoformat()),
                )
            else:
                db.execute(
                    "DELETE FROM evidence_retention_clocks WHERE attempt_id = %s",
                    (str(attempt.attempt_id),),
                )
            for metadata, content in artifacts:
                db.execute(
                    "INSERT INTO evidence VALUES (%s, %s, %s)",
                    (str(attempt.attempt_id), metadata.artifact_id, content),
                )
            db.execute(
                "UPDATE execution_jobs SET status=%s WHERE attempt_id=%s AND run_id=%s",
                (attempt.status, str(attempt.attempt_id), str(attempt.run_id)),
            )

    def latest_execution(self, run_id: UUID):
        from testatlas.domain.execution import ExecutionAttempt

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM executions WHERE run_id = %s "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (str(run_id),),
            ).fetchone()
        return ExecutionAttempt.model_validate_json(row[0]) if row else None

    def get_execution(self, run_id: UUID, attempt_id: UUID):
        from testatlas.domain.execution import ExecutionAttempt

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM executions WHERE run_id = %s AND id = %s",
                (str(run_id), str(attempt_id)),
            ).fetchone()
        return ExecutionAttempt.model_validate_json(row[0]) if row else None

    def list_executions(self, run_id: UUID, *, limit=20, before: UUID | None = None):
        from testatlas.domain.execution import ExecutionAttempt

        if type(limit) is not int or not 1 <= limit <= 51:
            raise ValueError("Execution history page size is unsupported.")
        with self._connect() as db:
            parameters = [str(run_id)]
            cursor = ""
            if before is not None:
                anchor = db.execute(
                    "SELECT created_at, id FROM executions WHERE run_id = %s AND id = %s",
                    (str(run_id), str(before)),
                ).fetchone()
                if anchor is None:
                    raise LookupError("Execution history cursor not found.")
                cursor = " AND (created_at < %s OR (created_at = %s AND id < %s))"
                parameters.extend((anchor[0], anchor[0], anchor[1]))
            parameters.append(limit)
            rows = db.execute(
                "SELECT id, payload FROM executions WHERE run_id = %s"
                + cursor
                + " ORDER BY created_at DESC, id DESC LIMIT %s",
                parameters,
            ).fetchall()
        attempts = [ExecutionAttempt.model_validate_json(row[1]) for row in rows]
        if any(
            str(attempt.attempt_id) != row[0] or attempt.run_id != run_id
            for row, attempt in zip(rows, attempts, strict=True)
        ):
            raise ValueError("Execution history identity mismatch.")
        return attempts

    def read_artifact(self, attempt_id: UUID, artifact_id: str) -> bytes | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT content FROM evidence WHERE attempt_id = %s AND artifact_id = %s "
                "AND NOT EXISTS (SELECT 1 FROM evidence_purges WHERE attempt_id = %s)",
                (str(attempt_id), artifact_id, str(attempt_id)),
            ).fetchone()
        return row[0] if row else None

    def save_analysis(self, analysis, initial_proposals=None):
        if initial_proposals is not None and initial_proposals.analysis_id != analysis.analysis_id:
            raise ValueError("Initial proposals must match this analysis.")
        with self._connect() as db:
            db.execute(
                "INSERT INTO source_analysis VALUES (%s, %s) ON CONFLICT(owner_id,run_id) DO "
                "UPDATE SET payload=excluded.payload",
                (str(analysis.run_id), analysis.model_dump_json()),
            )
            db.execute("DELETE FROM source_proposals WHERE run_id = %s", (str(analysis.run_id),))
            if initial_proposals is not None:
                db.execute(
                    "INSERT INTO source_proposals VALUES (%s, %s)",
                    (str(analysis.run_id), initial_proposals.model_dump_json()),
                )

    def get_analysis(self, run_id):
        from testatlas.domain.source_analysis import SourceAnalysis

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM source_analysis WHERE run_id = %s", (str(run_id),)
            ).fetchone()
        return SourceAnalysis.model_validate_json(row[0]) if row else None

    def get_source_review(self, run_id):
        """Read one stable owner-scoped plan, analysis and proposal revision."""
        from testatlas.domain.source_analysis import (
            SourceAnalysis,
            SourceProposalBatch,
            bind_source_proposals,
        )

        with self._connect(readonly=True) as db:
            parent = db.execute(
                "SELECT id,created_at,payload FROM run_plans WHERE id=%s", (str(run_id),)
            ).fetchone()
            if parent is None:
                raise LookupError("Source review not found.")
            analysis = db.execute(
                "SELECT payload FROM source_analysis WHERE run_id=%s", (str(run_id),)
            ).fetchone()
            batch = db.execute(
                "SELECT payload FROM source_proposals WHERE run_id=%s", (str(run_id),)
            ).fetchone()
        if analysis is None or batch is None:
            raise LookupError("Source review not found.")
        plan = SavedRunPlan.model_validate_json(parent[2])
        analysis = SourceAnalysis.model_validate_json(analysis[0])
        batch = SourceProposalBatch.model_validate_json(batch[0])
        if (
            str(plan.run_id) != parent[0]
            or plan.created_at.isoformat() != parent[1]
            or plan.run_id != analysis.run_id
            or plan.run_id != batch.run_id
            or analysis.repository != plan.inventory.repository
            or analysis.commit_sha != plan.inventory.commit_sha
            or batch.commit_sha != analysis.commit_sha
            or batch.analysis_id != analysis.analysis_id
        ):
            raise ValueError("Saved source revision mismatch.")
        bind_source_proposals(analysis, batch.proposals, provider=batch.provider, model=batch.model)
        return plan, analysis, batch

    def save_source_proposals(self, batch, *, expected_digest=None):
        with self._connect() as db:
            current = db.execute(
                "SELECT payload FROM source_analysis WHERE run_id = %s", (str(batch.run_id),)
            ).fetchone()
            if current is None or json.loads(current[0])["analysis_id"] != str(batch.analysis_id):
                raise ValueError("Source analysis changed; generate proposals again.")
            if expected_digest is not None:
                from testatlas.domain.source_analysis import SourceAnalysis, bind_source_proposals

                previous = db.execute(
                    "SELECT payload FROM source_proposals WHERE run_id=%s", (str(batch.run_id),)
                ).fetchone()
                parent = db.execute(
                    "SELECT payload FROM run_plans WHERE id=%s", (str(batch.run_id),)
                ).fetchone()
                analysis = SourceAnalysis.model_validate_json(current[0])
                plan = SavedRunPlan.model_validate_json(parent[0]) if parent else None
                if (
                    previous is None
                    or sha256(previous[0].encode()).hexdigest() != expected_digest
                    or plan is None
                    or plan.run_id != batch.run_id
                    or analysis.run_id != batch.run_id
                    or analysis.commit_sha != batch.commit_sha
                    or plan.inventory.commit_sha != analysis.commit_sha
                    or plan.inventory.repository != analysis.repository
                ):
                    raise ValueError("Source review changed; generate proposals again.")
                bind_source_proposals(
                    analysis, batch.proposals, provider=batch.provider, model=batch.model
                )
            db.execute(
                "INSERT INTO source_proposals VALUES (%s, %s) ON CONFLICT(owner_id,run_id) DO "
                "UPDATE SET payload=excluded.payload",
                (str(batch.run_id), batch.model_dump_json()),
            )

    def get_source_proposals(self, run_id):
        from testatlas.domain.source_analysis import SourceProposalBatch

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM source_proposals WHERE run_id = %s", (str(run_id),)
            ).fetchone()
        return SourceProposalBatch.model_validate_json(row[0]) if row else None

    def save_compiled_plan(self, plan):
        origin = plan.compilation
        if origin is None:
            raise ValueError("Compiled plan requires an origin.")
        with self._connect() as db:
            parent = db.execute(
                "SELECT payload FROM run_plans WHERE id=%s", (str(origin.source_run_id),)
            ).fetchone()
            if (
                parent is None
                or SavedRunPlan.model_validate_json(parent[0]).repository_access
                != plan.repository_access
            ):
                raise ValueError("Compiled plans must preserve repository access scope.")
            analysis = db.execute(
                "SELECT payload FROM source_analysis WHERE run_id = %s",
                (str(origin.source_run_id),),
            ).fetchone()
            proposals = db.execute(
                "SELECT payload FROM source_proposals WHERE run_id = %s",
                (str(origin.source_run_id),),
            ).fetchone()
            if (
                analysis is None
                or proposals is None
                or json.loads(analysis[0])["analysis_id"] != str(origin.analysis_id)
                or sha256(proposals[0].encode()).hexdigest() != origin.proposal_digest
            ):
                raise ValueError("Source review changed before the compiled plan was saved.")
            db.execute(
                "INSERT INTO run_plans VALUES (%s, %s, %s)",
                (str(plan.run_id), plan.created_at.isoformat(), plan.model_dump_json()),
            )

    def get_failure_ranking(self, run_id, attempt_id):
        from testatlas.domain.failure_explanation import SavedFailureRanking

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM failure_rankings WHERE run_id = %s AND attempt_id = %s",
                (str(run_id), str(attempt_id)),
            ).fetchone()
        return SavedFailureRanking.model_validate_json(row[0]) if row else None

    def save_failure_ranking(self, ranking):
        from testatlas.domain.execution import ExecutionAttempt
        from testatlas.services.failure_explanations import explanation_digest

        with self._connect() as db:
            plan = db.execute(
                "SELECT payload FROM run_plans WHERE id = %s", (str(ranking.run_id),)
            ).fetchone()
            attempt = db.execute(
                "SELECT payload FROM executions WHERE run_id = %s AND id = %s",
                (str(ranking.run_id), str(ranking.attempt_id)),
            ).fetchone()
            if (
                plan is None
                or attempt is None
                or explanation_digest(
                    SavedRunPlan.model_validate_json(plan[0]),
                    ExecutionAttempt.model_validate_json(attempt[0]),
                )
                != ranking.report_digest
            ):
                raise ValueError("Execution evidence changed; refresh before prioritizing.")
            db.execute(
                "INSERT INTO failure_rankings VALUES (%s, %s, %s) "
                "ON CONFLICT(owner_id,attempt_id) DO UPDATE SET payload=excluded.payload",
                (str(ranking.run_id), str(ranking.attempt_id), ranking.model_dump_json()),
            )
