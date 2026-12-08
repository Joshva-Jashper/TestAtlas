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
