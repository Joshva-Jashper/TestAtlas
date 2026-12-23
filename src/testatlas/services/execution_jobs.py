"""Bounded SQLite queue. No credentials, expiry-based lease stealing or automatic replay."""

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from testatlas.domain.execution import MAX_EXECUTION_TESTS
from testatlas.domain.execution_job import ExecutionJob
from testatlas.domain.test_credentials import required_secrets
from testatlas.services.preflight import PreflightBusy
from testatlas.services.queue_health import QueueHealthStore
from testatlas.services.worker_tasks import durable_write


class QueueFull(ValueError):
    pass


class ExecutionJobStore:
    def __init__(self, store, *, initialize=True):
        self.store = store
        if initialize:
            store.initialize_executions()

    @staticmethod
    def validate_plan(plan):
        if plan.repository_access == "private":
            raise ValueError("Private repository checkout cannot be queued.")
        if required_secrets(plan) or any(case.requires_bearer for case in plan.tests):
            raise ValueError("Credentialed runs require immediate execution.")
        if not plan.tests or len(plan.tests) > MAX_EXECUTION_TESTS:
            raise ValueError("Queue requires a supported nonempty suite.")

    def enqueue(self, plan):
        self.validate_plan(plan)
        digest = sha256(plan.model_dump_json().encode()).hexdigest()
        job_id = uuid4()
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute(
                "SELECT payload FROM run_plans WHERE id = ?", (str(plan.run_id),)
            ).fetchone()
            if saved is None or sha256(saved[0].encode()).hexdigest() != digest:
                raise ValueError("Saved plan changed before enqueue.")
            existing = db.execute(
                "SELECT id FROM execution_jobs WHERE run_id = ? AND status IN ('queued','running')",
                (str(plan.run_id),),
            ).fetchone()
            if existing:
                job_id = existing[0]
            else:
                count = db.execute(
                    "SELECT count(*) FROM execution_jobs WHERE status IN ('queued','running')"
                ).fetchone()[0]
                if count >= 100:
                    raise QueueFull("Execution queue is full.")
                db.execute(
                    "INSERT INTO execution_jobs VALUES (?, ?, ?, ?, ?, 'queued', NULL, 0)",
                    (
                        str(job_id),
                        str(plan.run_id),
                        plan.inventory.commit_sha,
                        digest,
                        datetime.now(UTC).isoformat(),
                    ),
                )
        return self.get(plan.run_id, job_id)

    def get(self, run_id, job_id):
        with self.store._connect() as db:
            row = db.execute(
                "SELECT j.id,j.run_id,j.commit_sha,j.created_at,j.status,j.attempt_id,"
                "j.cancel_requested,e.payload FROM execution_jobs j LEFT JOIN executions e "
                "ON e.id=j.attempt_id AND e.run_id=j.run_id WHERE j.run_id=? AND j.id=?",
                (str(run_id), str(job_id)),
            ).fetchone()
        if row is None:
            return None
        from testatlas.domain.execution import ExecutionAttempt

        attempt = ExecutionAttempt.model_validate_json(row[7]) if row[7] else None
        if row[5] and (
            attempt is None
            or str(attempt.attempt_id) != row[5]
            or str(attempt.run_id) != row[1]
            or attempt.commit_sha != row[2]
            or attempt.status != row[4]
        ):
            raise ValueError("Job execution identity mismatch.")
        return ExecutionJob(
            job_id=row[0],
            run_id=row[1],
            commit_sha=row[2],
            created_at=row[3],
            status=row[4],
            attempt_id=row[5],
            cancel_requested=bool(row[6]),
            reason_code=attempt.reason_code
            if attempt
            else ("user_cancelled" if row[4] == "cancelled" else None),
            cleanup_confirmed=attempt.cleanup_confirmed if attempt else None,
        )

    def list_recent(self, run_id):
        with self.store._connect() as db:
            rows = db.execute(
                "SELECT id FROM execution_jobs WHERE run_id=? "
                "ORDER BY created_at DESC,id DESC LIMIT 20",
                (str(run_id),),
            ).fetchall()
        return [self.get(run_id, row[0]) for row in rows]

    def pending(self):
        with self.store._connect() as db:
            rows = db.execute(
                "SELECT j.id,j.run_id,json_extract(p.payload,'$.inventory.repository') "
                "FROM execution_jobs j JOIN run_plans p ON p.id=j.run_id "
                "WHERE j.status IN ('queued','running') ORDER BY j.created_at,j.id LIMIT 100"
            ).fetchall()
        return [(self.get(row[1], row[0]), str(row[2] or "Saved repository")) for row in rows]

    def next_plan(self):
        with self.store._connect() as db:
            row = db.execute(
                "SELECT id,run_id FROM execution_jobs WHERE status='queued' "
                "ORDER BY created_at,id LIMIT 1"
            ).fetchone()
        return (row[0], self.store.get(row[1])) if row else None

    def request_cancel(self, run_id, job_id):
        with self.store._connect() as db:
            db.execute(
                "UPDATE execution_jobs SET cancel_requested=1, status=CASE WHEN status='queued' "
                "THEN 'cancelled' ELSE status END WHERE run_id=? AND id=? "
                "AND status IN ('queued','running')",
                (str(run_id), str(job_id)),
            )
        return self.get(run_id, job_id)

    def claim(self, job_id, plan, attempt):
        """Lease, execution and queue transition commit together or all roll back."""
        self.validate_plan(plan)
        if (
            attempt.run_id != plan.run_id
            or attempt.commit_sha != plan.inventory.commit_sha
            or attempt.restricted_evidence
            or attempt.status != "running"
        ):
            raise ValueError("Queue attempt does not match this saved plan.")
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT run_id,commit_sha,plan_sha256 FROM execution_jobs WHERE id=? "
                "AND status='queued' AND cancel_requested=0",
                (str(job_id),),
            ).fetchone()
            if row is None:
                raise PreflightBusy("Queue request is no longer pending.")
            saved = db.execute(
                "SELECT payload FROM run_plans WHERE id=?", (str(plan.run_id),)
            ).fetchone()
            if (
                row[0] != str(plan.run_id)
                or row[1] != plan.inventory.commit_sha
                or row[2] != sha256(plan.model_dump_json().encode()).hexdigest()
                or saved is None
                or row[2] != sha256(saved[0].encode()).hexdigest()
            ):
                raise ValueError("Queued plan identity changed.")
            db.execute("INSERT INTO worker_lease VALUES (1, ?)", (str(attempt.attempt_id),))
            db.execute(
                "INSERT INTO executions VALUES (?, ?, ?, ?)",
                (
                    str(attempt.attempt_id),
                    str(attempt.run_id),
                    attempt.events[0].occurred_at.isoformat(),
                    attempt.model_dump_json(),
                ),
            )
            db.execute(
                "UPDATE execution_jobs SET status='running',attempt_id=? WHERE id=?",
                (str(attempt.attempt_id), str(job_id)),
            )


class ExecutionQueueWorker:
    def __init__(self, service):
        self.service = service
        self.jobs = ExecutionJobStore(service.store)
        self.health = QueueHealthStore(service.store)
        self.worker_id = uuid4()
        self.active = None

    async def heartbeat(self, *, stopped=False):
        attempt_id = None
        if self.active:
            run_id, job_id = self.active
            job = await asyncio.to_thread(self.jobs.get, run_id, job_id)
            attempt_id = job.attempt_id
        await durable_write(self.health.record, self.worker_id, attempt_id, stopped)

    async def tick(self):
        await self.heartbeat()
        try:
            await self._tick()
        finally:
            await self.heartbeat()

    async def _tick(self):
        if self.active:
            run_id, job_id = self.active
            job = await asyncio.to_thread(self.jobs.get, run_id, job_id)
            task = self.service.tasks[run_id]
            if job.cancel_requested and not task.done():
                await self.service.cancel(run_id)
            if not task.done():
                return
            await task
            self.active = None
        candidate = await asyncio.to_thread(self.jobs.next_plan)
        if candidate is None:
            return
        job_id, plan = candidate
        try:
            await self.service.start(plan, job_id=job_id)
        except PreflightBusy:
            return
        self.active = plan.run_id, job_id

    async def run(self, stop, *, poll_seconds=1):
        try:
            while not stop.is_set():
                await self.tick()
                try:
                    await asyncio.wait_for(stop.wait(), timeout=poll_seconds)
                except TimeoutError:
                    pass
        finally:
            try:
                await self.service.close()
            finally:
                await self.heartbeat(stopped=True)
