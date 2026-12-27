"""Single-worker setup coordination. Test execution remains a separate milestone."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID, uuid4

import psycopg

from testatlas.domain.preflight import PreflightAttempt, PreflightEvent
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.sandbox.contracts import (
    SandboxLimits,
    SandboxSecurityPolicy,
    build_sandbox_run_request,
)
from testatlas.sandbox.docker_setup import CleanupFailure, SetupFailure
from testatlas.sandbox.source import GitHubSource, SourceRejected
from testatlas.services.run_store import RunPlanStore
from testatlas.services.worker_tasks import durable_write


class PreflightBusy(RuntimeError):
    pass


class SetupBackend(Protocol):
    async def prepare(self, request, source, phase) -> None: ...


@dataclass(frozen=True)
class WorkerPolicy:
    security: SandboxSecurityPolicy
    limits: SandboxLimits


class PreflightService:
    def __init__(
        self,
        store: RunPlanStore,
        *,
        backend: SetupBackend | None = None,
        policy: WorkerPolicy | None = None,
        source: GitHubSource | None = None,
    ) -> None:
        self.store, self.backend, self.policy = store, backend, policy
        self.source = source or GitHubSource()
        self.tasks: dict[UUID, asyncio.Task] = {}
        self.lock = asyncio.Lock()
        self.store.initialize_executions()

    async def start(self, plan: SavedRunPlan, *, private_source=None) -> PreflightAttempt:
        try:
            return await self._start(plan, private_source=private_source)
        except BaseException:
            if private_source is not None:
                private_source.discard()
            raise

    async def _start(self, plan, *, private_source=None):
        if plan.repository_access == "private" and private_source is None:
            raise PreflightBusy("Private repository checkout requires request-only credentials.")
        if private_source is not None and not private_source.matches(plan):
            raise PreflightBusy("Private checkout does not match this run.")
        async with self.lock:
            self.tasks = {key: task for key, task in self.tasks.items() if not task.done()}
            if self.tasks:
                raise PreflightBusy("A preflight is already active on this worker.")
            if await asyncio.to_thread(self.store.has_unconfirmed_cleanup):
                raise PreflightBusy("Unconfirmed cleanup requires operator reconciliation.")
            latest = await asyncio.to_thread(self.store.latest_preflight, plan.run_id)
            if latest is not None and latest.status == "running":
                raise PreflightBusy("Previous preflight needs reconciliation before retrying.")
            attempt = PreflightAttempt(
                attempt_id=uuid4(),
                run_id=plan.run_id,
                commit_sha=plan.inventory.commit_sha,
                events=(PreflightEvent(phase="queued"),),
            )
            try:
                await asyncio.to_thread(self.store.claim_worker, attempt.attempt_id)
                try:
                    await durable_write(self.store.save_preflight, attempt)
                except Exception:
                    await durable_write(self.store.release_worker, attempt.attempt_id)
                    raise
            except psycopg.IntegrityError as exc:
                raise PreflightBusy("Another worker owns an active preflight.") from exc
            task = asyncio.create_task(self._run(plan, attempt, private_source))
            self.tasks[plan.run_id] = task
            # Ensure the task has entered its cancellation handler before returning its ID.
            await asyncio.sleep(0)
            return attempt

    async def _run(
        self, plan: SavedRunPlan, attempt: PreflightAttempt, private_source=None
    ) -> None:
        async def save(**updates):
            nonlocal attempt
            attempt = PreflightAttempt.model_validate({**attempt.model_dump(), **updates})
            await durable_write(self.store.save_preflight, attempt)

        async def phase(name):
            await save(events=(*attempt.events, PreflightEvent(phase=name)))

        try:
            if self.backend is None or self.policy is None:
                await save(
                    status="blocked", reason_code="sandbox_not_configured", cleanup_confirmed=True
                )
                return
            try:
                request = build_sandbox_run_request(
                    run_id=attempt.attempt_id,
                    repository=plan.inventory.repository,
                    setup_plan=plan.setup,
                    security=self.policy.security,
                    limits=self.policy.limits,
                )
            except ValueError:
                await save(
                    status="blocked", reason_code="setup_plan_not_ready", cleanup_confirmed=True
                )
                return
            async with asyncio.timeout(self.policy.limits.wall_time_seconds):
                if hasattr(self.backend, "daemon_identity"):
                    from testatlas.services.reconciliation import ReconciliationStore

                    identity = await self.backend.daemon_identity()
                    await durable_write(
                        ReconciliationStore(self.store).bind,
                        attempt.attempt_id,
                        identity,
                        self.policy.limits.wall_time_seconds,
                    )
                await phase("checkout")
                source = await (private_source or self.source).fetch(request)
                await save(source_sha256=source.sha256)
                await self.backend.prepare(request, source, phase)
            await save(status="ready", cleanup_confirmed=True)
        except SourceRejected as exc:
            await save(status="blocked", reason_code=str(exc), cleanup_confirmed=True)
        except CleanupFailure:
            await save(status="failed", reason_code="cleanup_unconfirmed", cleanup_confirmed=False)
        except SetupFailure as exc:
            await save(status="failed", reason_code=exc.code, cleanup_confirmed=True)
        except TimeoutError:
            await save(status="timed_out", reason_code="preflight_deadline", cleanup_confirmed=True)
        except asyncio.CancelledError:
            await save(status="cancelled", reason_code="user_cancelled", cleanup_confirmed=True)
        except Exception:
            # Do not persist credentials, raw daemon output, tracebacks, or repository logs.
            await save(status="failed", reason_code="worker_error", cleanup_confirmed=False)

        finally:
            if private_source is not None:
                private_source.discard()
            if attempt.cleanup_confirmed:
                await durable_write(self.store.release_worker, attempt.attempt_id)

    async def cancel(self, run_id: UUID) -> bool:
        task = self.tasks.get(run_id)
        if task is None or task.done():
            return False
        if not task.cancelling():
            task.cancel()
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # A late cancel can arrive during the final durable lease release, after the
            # terminal state was saved. Cleanup has finished; do not abort app shutdown.
            if not task.cancelled():
                raise
        return True

    async def close(self) -> None:
        for run_id in list(self.tasks):
            await self.cancel(run_id)
