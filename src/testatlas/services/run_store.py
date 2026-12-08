"""Small single-owner SQLite store. All values use parameterized SQL."""

import sqlite3
from pathlib import Path
from uuid import UUID

from testatlas.domain.run_plan import SavedRunPlan


class RunPlanStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS run_plans "
                "(id TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL)"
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
        with self._connect() as db:
            rows = db.execute(
                "SELECT payload FROM run_plans ORDER BY created_at DESC, id DESC LIMIT 50"
            ).fetchall()
        return [SavedRunPlan.model_validate_json(row[0]) for row in rows]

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
