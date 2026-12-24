"""Small single-owner SQLite store. All values use parameterized SQL."""

import json
import os
import sqlite3
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from testatlas.domain.run_plan import SavedRunPlan
from testatlas.services.evidence_storage import (
    DEFAULT_EVIDENCE_LIMIT_BYTES,
    EvidenceStorage,
    EvidenceStorageFull,
)


class RunPlanStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Evidence can include private page data; do not create a world-readable database.
        descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
        finally:
            os.close(descriptor)
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS run_plans "
                "(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS run_plan_order ON run_plans(created_at DESC,id DESC)"
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def save(self, plan: SavedRunPlan) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO run_plans VALUES (?, ?, ?)",
                (str(plan.run_id), plan.created_at.isoformat(), plan.model_dump_json()),
            )

    def get(self, run_id: UUID) -> SavedRunPlan | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM run_plans WHERE id = ?", (str(run_id),)
            ).fetchone()
        return SavedRunPlan.model_validate_json(row[0]) if row else None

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
            db.execute("BEGIN")
            where, values = "", ()
            if before is not None:
                cursor = db.execute(
                    "SELECT id,created_at,payload FROM run_plans WHERE id=?", (str(before),)
                ).fetchone()
                if cursor is None:
                    raise LookupError("Run cursor not found")
                decode(cursor)
                where = "WHERE created_at < ? OR (created_at = ? AND id < ?) "
                values = (cursor[1], cursor[1], cursor[0])
            rows = db.execute(
                "SELECT id,created_at,payload FROM run_plans "
                + where
                + "ORDER BY created_at DESC, id DESC LIMIT ?",
                (*values, limit + 1),
            ).fetchall()
        plans = [decode(row) for row in rows]
        return plans[:limit], plans[limit - 1].run_id if len(plans) > limit else None

    def list_reconciliations(self):
        with self._connect() as db:
            rows = db.execute(
                "SELECT payload FROM reconciliations "
                "ORDER BY json_extract(payload, '$.occurred_at') DESC, attempt_id DESC LIMIT 20"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    def initialize_preflights(self) -> None:
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS preflights "
                "(id TEXT PRIMARY KEY, run_id TEXT NOT NULL, created_at TEXT NOT NULL, "
                "payload TEXT NOT NULL, status TEXT NOT NULL)"
            )
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS one_active_preflight "
                "ON preflights(status) WHERE status = 'running'"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS preflight_runs ON preflights(run_id, created_at)"
            )

    def save_preflight(self, attempt) -> None:
        with self._connect() as db:
            db.execute(
                "INSERT INTO preflights VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload, "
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
                "SELECT payload FROM preflights WHERE run_id = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (str(run_id),),
            ).fetchone()
        return PreflightAttempt.model_validate_json(row[0]) if row else None

    def has_unconfirmed_cleanup(self) -> bool:
        with self._connect() as db:
            row = db.execute(
                "SELECT 1 FROM preflights WHERE status != 'running' "
                "AND json_extract(payload, '$.cleanup_confirmed') = 0 LIMIT 1"
            ).fetchone()
        return row is not None

    def initialize_executions(self) -> None:
        self.initialize_preflights()
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS evidence_storage_policy ("
                "slot INTEGER PRIMARY KEY CHECK(slot=1), "
                "limit_bytes INTEGER NOT NULL CHECK(limit_bytes>0), "
                "revision INTEGER NOT NULL CHECK(revision>=0))"
            )
            db.execute(
                "INSERT OR IGNORE INTO evidence_storage_policy VALUES (1,?,0)",
                (DEFAULT_EVIDENCE_LIMIT_BYTES,),
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS sandbox_bindings (attempt_id TEXT PRIMARY KEY, "
                "daemon_id TEXT NOT NULL, not_before TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS reconciliations (attempt_id TEXT PRIMARY KEY, "
                "payload TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS queue_worker_contacts (worker_id TEXT PRIMARY KEY, "
                "last_seen TEXT NOT NULL, attempt_id TEXT, stopped INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS execution_jobs (id TEXT PRIMARY KEY, "
                "run_id TEXT NOT NULL, commit_sha TEXT NOT NULL, plan_sha256 TEXT NOT NULL, "
                "created_at TEXT NOT NULL, status TEXT NOT NULL, attempt_id TEXT UNIQUE, "
                "cancel_requested INTEGER NOT NULL)"
            )
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS one_pending_job_per_run "
                "ON execution_jobs(run_id) WHERE status IN ('queued','running')"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS execution_job_order "
                "ON execution_jobs(status,created_at,id)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS worker_lease (slot INTEGER PRIMARY KEY, owner TEXT)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS executions (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, "
                "created_at TEXT NOT NULL, payload TEXT NOT NULL)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS execution_history ON executions(run_id, created_at, id)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS evidence (attempt_id TEXT NOT NULL, "
                "artifact_id TEXT NOT NULL, content BLOB NOT NULL, "
                "PRIMARY KEY(attempt_id, artifact_id))"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS evidence_retention_clocks "
                "(attempt_id TEXT PRIMARY KEY, saved_at TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS evidence_purges "
                "(attempt_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )

    def artifact_purge(self, attempt_id: UUID):
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM evidence_purges WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        return json.loads(row[0]) if row else None

    def claim_worker(self, attempt_id: UUID) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO worker_lease VALUES (1, ?)", (str(attempt_id),))

    def release_worker(self, attempt_id: UUID) -> None:
        with self._connect() as db:
            db.execute("DELETE FROM worker_lease WHERE owner = ?", (str(attempt_id),))

    def save_execution(self, attempt, artifacts=()) -> None:
        artifacts = tuple(artifacts)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM evidence_purges WHERE attempt_id = ?", (str(attempt.attempt_id),)
            ).fetchone():
                raise ValueError("Purged executions cannot be changed or restored.")
            incoming_bytes = sum(len(content) for _, content in artifacts)
            if incoming_bytes:
                quota = EvidenceStorage.read(db)
                if quota["used_bytes"] + incoming_bytes > quota["limit_bytes"]:
                    raise EvidenceStorageFull("evidence_storage_limit")
            db.execute(
                "INSERT INTO executions VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET payload = excluded.payload",
                (
                    str(attempt.attempt_id),
                    str(attempt.run_id),
                    attempt.events[0].occurred_at.isoformat(),
                    attempt.model_dump_json(),
                ),
            )
            if attempt.status != "running":
                db.execute(
                    "INSERT INTO evidence_retention_clocks VALUES (?, ?) "
                    "ON CONFLICT(attempt_id) DO UPDATE SET saved_at = excluded.saved_at",
                    (str(attempt.attempt_id), datetime.now(UTC).isoformat()),
                )
            else:
                db.execute(
                    "DELETE FROM evidence_retention_clocks WHERE attempt_id = ?",
                    (str(attempt.attempt_id),),
                )
            for metadata, content in artifacts:
                db.execute(
                    "INSERT INTO evidence VALUES (?, ?, ?)",
                    (str(attempt.attempt_id), metadata.artifact_id, content),
                )
            db.execute(
                "UPDATE execution_jobs SET status=? WHERE attempt_id=? AND run_id=?",
                (attempt.status, str(attempt.attempt_id), str(attempt.run_id)),
            )

    def latest_execution(self, run_id: UUID):
        from testatlas.domain.execution import ExecutionAttempt

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM executions WHERE run_id = ? "
                "ORDER BY created_at DESC, id DESC LIMIT 1",
                (str(run_id),),
            ).fetchone()
        return ExecutionAttempt.model_validate_json(row[0]) if row else None

    def get_execution(self, run_id: UUID, attempt_id: UUID):
        from testatlas.domain.execution import ExecutionAttempt

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM executions WHERE run_id = ? AND id = ?",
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
                    "SELECT created_at, id FROM executions WHERE run_id = ? AND id = ?",
                    (str(run_id), str(before)),
                ).fetchone()
                if anchor is None:
                    raise LookupError("Execution history cursor not found.")
                cursor = " AND (created_at < ? OR (created_at = ? AND id < ?))"
                parameters.extend((anchor[0], anchor[0], anchor[1]))
            parameters.append(limit)
            rows = db.execute(
                "SELECT id, payload FROM executions WHERE run_id = ?"
                + cursor
                + " ORDER BY created_at DESC, id DESC LIMIT ?",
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
                "SELECT content FROM evidence WHERE attempt_id = ? AND artifact_id = ? "
                "AND NOT EXISTS (SELECT 1 FROM evidence_purges WHERE attempt_id = ?)",
                (str(attempt_id), artifact_id, str(attempt_id)),
            ).fetchone()
        return row[0] if row else None

    def initialize_analysis(self):
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS source_analysis (run_id TEXT PRIMARY KEY, "
                "payload TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS source_proposals (run_id TEXT PRIMARY KEY, "
                "payload TEXT NOT NULL)"
            )

    def save_analysis(self, analysis, initial_proposals=None):
        if initial_proposals is not None and initial_proposals.analysis_id != analysis.analysis_id:
            raise ValueError("Initial proposals must match this analysis.")
        with self._connect() as db:
            db.execute(
                "INSERT INTO source_analysis VALUES (?, ?) ON CONFLICT(run_id) DO "
                "UPDATE SET payload=excluded.payload",
                (str(analysis.run_id), analysis.model_dump_json()),
            )
            db.execute("DELETE FROM source_proposals WHERE run_id = ?", (str(analysis.run_id),))
            if initial_proposals is not None:
                db.execute(
                    "INSERT INTO source_proposals VALUES (?, ?)",
                    (str(analysis.run_id), initial_proposals.model_dump_json()),
                )

    def get_analysis(self, run_id):
        from testatlas.domain.source_analysis import SourceAnalysis

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM source_analysis WHERE run_id = ?", (str(run_id),)
            ).fetchone()
        return SourceAnalysis.model_validate_json(row[0]) if row else None

    def save_source_proposals(self, batch):
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT payload FROM source_analysis WHERE run_id = ?", (str(batch.run_id),)
            ).fetchone()
            if current is None or json.loads(current[0])["analysis_id"] != str(batch.analysis_id):
                raise ValueError("Source analysis changed; generate proposals again.")
            db.execute(
                "INSERT INTO source_proposals VALUES (?, ?) ON CONFLICT(run_id) DO "
                "UPDATE SET payload=excluded.payload",
                (str(batch.run_id), batch.model_dump_json()),
            )

    def get_source_proposals(self, run_id):
        from testatlas.domain.source_analysis import SourceProposalBatch

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM source_proposals WHERE run_id = ?", (str(run_id),)
            ).fetchone()
        return SourceProposalBatch.model_validate_json(row[0]) if row else None

    def save_compiled_plan(self, plan):
        origin = plan.compilation
        if origin is None:
            raise ValueError("Compiled plan requires an origin.")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            parent = db.execute(
                "SELECT payload FROM run_plans WHERE id=?", (str(origin.source_run_id),)
            ).fetchone()
            if (
                parent is None
                or SavedRunPlan.model_validate_json(parent[0]).repository_access
                != plan.repository_access
            ):
                raise ValueError("Compiled plans must preserve repository access scope.")
            analysis = db.execute(
                "SELECT payload FROM source_analysis WHERE run_id = ?", (str(origin.source_run_id),)
            ).fetchone()
            proposals = db.execute(
                "SELECT payload FROM source_proposals WHERE run_id = ?",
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
                "INSERT INTO run_plans VALUES (?, ?, ?)",
                (str(plan.run_id), plan.created_at.isoformat(), plan.model_dump_json()),
            )

    def initialize_failure_rankings(self):
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS failure_rankings "
                "(run_id TEXT NOT NULL, attempt_id TEXT PRIMARY KEY, payload TEXT NOT NULL)"
            )

    def get_failure_ranking(self, run_id, attempt_id):
        from testatlas.domain.failure_explanation import SavedFailureRanking

        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM failure_rankings WHERE run_id = ? AND attempt_id = ?",
                (str(run_id), str(attempt_id)),
            ).fetchone()
        return SavedFailureRanking.model_validate_json(row[0]) if row else None

    def save_failure_ranking(self, ranking):
        from testatlas.domain.execution import ExecutionAttempt
        from testatlas.services.failure_explanations import explanation_digest

        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            plan = db.execute(
                "SELECT payload FROM run_plans WHERE id = ?", (str(ranking.run_id),)
            ).fetchone()
            attempt = db.execute(
                "SELECT payload FROM executions WHERE run_id = ? AND id = ?",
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
                "INSERT INTO failure_rankings VALUES (?, ?, ?) "
                "ON CONFLICT(attempt_id) DO UPDATE SET payload=excluded.payload",
                (str(ranking.run_id), str(ranking.attempt_id), ranking.model_dump_json()),
            )
