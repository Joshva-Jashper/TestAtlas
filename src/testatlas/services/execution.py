"""Durable single-worker execution coordination, with fail-closed defaults."""

import asyncio
from uuid import uuid4

import psycopg

from testatlas.domain.execution import MAX_EXECUTION_TESTS, ExecutionAttempt, ExecutionEvent
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.test_credentials import TestCredentials, required_secrets
from testatlas.sandbox.contracts import build_sandbox_run_request
from testatlas.sandbox.docker_setup import CleanupFailure, SetupFailure
from testatlas.sandbox.evidence import EvidenceRejected, revalidate_bundle
from testatlas.sandbox.process import ProcessLimit
from testatlas.sandbox.source import GitHubSource, SourceRejected
from testatlas.services.evidence_storage import EvidenceStorageFull
from testatlas.services.preflight import PreflightBusy, PreflightService
from testatlas.services.reviewed_execution import claim_reviewed_execution
from testatlas.services.run_store import RunPlanStore
from testatlas.services.worker_tasks import durable_write


class ExecutionService:
    cancel = PreflightService.cancel
    close = PreflightService.close

    def __init__(self, store: RunPlanStore, *, backend=None, policy=None, source=None):
        self.store, self.backend, self.policy = store, backend, policy
        self.source = source or GitHubSource()
        self.tasks = {}
        self.lock = asyncio.Lock()
        store.initialize_executions()

    async def start(
        self,
        plan: SavedRunPlan,
        credentials: TestCredentials | None = None,
        *,
        job_id=None,
        private_source=None,
        review=None,
    ) -> ExecutionAttempt:
        try:
            return await self._start(
                plan, credentials, job_id=job_id, private_source=private_source, review=review
            )
        except BaseException:
            if private_source is not None:
                private_source.discard()
            raise

    async def _start(
        self, plan, credentials=None, *, job_id=None, private_source=None, review=None
    ):
        if job_id is not None and review is not None:
            raise ValueError("Queue jobs cannot use immediate admission.")
        if job_id is not None and private_source is not None:
            raise ValueError("Queue jobs cannot carry GitHub credentials.")
        if plan.repository_access == "private" and private_source is None:
            raise PreflightBusy("Private repository checkout requires request-only credentials.")
        if private_source is not None and not private_source.matches(plan):
            raise PreflightBusy("Private checkout does not match this run.")
        if job_id is not None and credentials is not None:
            raise ValueError("Queue jobs cannot carry credentials.")
        if credentials is not None:
            credentials.bind(plan)
            if self.backend is not None and not getattr(
                self.backend, "supports_credentials", False
            ):
                raise ValueError("This worker cannot accept execution credentials.")
        elif required_secrets(plan) or any(case.requires_bearer for case in plan.tests):
            raise ValueError("Supply the named test credentials for this execution.")
        async with self.lock:
            self.tasks = {key: task for key, task in self.tasks.items() if not task.done()}
            if self.tasks or await asyncio.to_thread(self.store.has_unconfirmed_cleanup):
                raise PreflightBusy("Worker is busy or needs cleanup reconciliation.")
            latest = await asyncio.to_thread(self.store.latest_execution, plan.run_id)
            if latest and latest.status == "running":
                raise PreflightBusy("Previous execution needs reconciliation.")
            attempt = ExecutionAttempt(
                attempt_id=uuid4(),
                run_id=plan.run_id,
                commit_sha=plan.inventory.commit_sha,
                restricted_evidence=credentials is not None,
                events=(ExecutionEvent(phase="queued"),),
            )
            try:
                if job_id is not None:
                    from testatlas.services.execution_jobs import ExecutionJobStore

                    await durable_write(ExecutionJobStore(self.store).claim, job_id, plan, attempt)
                elif review is not None:
                    await durable_write(
                        claim_reviewed_execution, self.store, plan, attempt, *review
                    )
                else:
                    await asyncio.to_thread(self.store.claim_worker, attempt.attempt_id)
            except psycopg.IntegrityError as exc:
                raise PreflightBusy("Another setup or execution owns this worker.") from exc
            if job_id is None and review is None:
                try:
                    await durable_write(self.store.save_execution, attempt)
                except Exception:
                    await durable_write(self.store.release_worker, attempt.attempt_id)
                    raise
            self.tasks[plan.run_id] = asyncio.create_task(
                self._run(plan, attempt, credentials, private_source)
            )
            await asyncio.sleep(0)
            return attempt

    async def _run(self, plan, attempt, credentials=None, private_source=None):
        async def save(artifacts=(), **updates):
            nonlocal attempt
            attempt = ExecutionAttempt.model_validate({**attempt.model_dump(), **updates})
            await durable_write(self.store.save_execution, attempt, artifacts)

        async def phase(name):
            await save(events=(*attempt.events, ExecutionEvent(phase=name)))

        try:
            if self.backend is None or self.policy is None:
                await save(
                    status="blocked", reason_code="execution_not_configured", cleanup_confirmed=True
                )
                return
            if not plan.tests or len(plan.tests) > MAX_EXECUTION_TESTS:
                await save(
                    status="blocked", reason_code="suite_size_unsupported", cleanup_confirmed=True
                )
                return
            try:
                request = build_sandbox_run_request(
                    run_id=attempt.attempt_id,
                    repository=plan.inventory.repository,
                    setup_plan=plan.setup,
                    limits=self.policy.limits,
                    security=self.policy.security,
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
                if credentials is None:
                    bundle = await self.backend.execute(request, source, plan, phase)
                else:
                    bundle = await self.backend.execute(
                        request, source, plan, phase, credentials=credentials
                    )
            bundle = revalidate_bundle(
                bundle,
                plan,
                self.policy.limits.total_artifact_bytes,
                attempt.attempt_id,
                restricted=attempt.restricted_evidence,
            )
            passed = all(outcome.status == "passed" for outcome in bundle.outcomes)
            # Commit outcomes and evidence bytes atomically after both containers are removed.
            attempt = ExecutionAttempt.model_validate(
                {
                    **attempt.model_dump(),
                    "status": "succeeded" if passed else "failed",
                    "cleanup_confirmed": True,
                    "reason_code": None
                    if passed
                    else (
                        "discovery_incomplete"
                        if plan.suite_kind == "discovery"
                        else "tests_not_passed"
                    ),
                    "outcomes": bundle.outcomes,
                    "artifacts": tuple(metadata for metadata, _ in bundle.artifacts),
                }
            )
            await durable_write(self.store.save_execution, attempt, bundle.artifacts)
        except EvidenceStorageFull:
            # Cleanup finished before the atomic artifact commit. No partial result or
            # file inventory may claim a verified pass when its evidence could not be saved.
            attempt = ExecutionAttempt.model_validate(
                {
                    **attempt.model_dump(),
                    "status": "blocked",
                    "reason_code": "evidence_storage_limit",
                    "cleanup_confirmed": True,
                    "outcomes": (),
                    "artifacts": (),
                }
            )
            await durable_write(self.store.save_execution, attempt)
        except SourceRejected as exc:
            await save(status="blocked", reason_code=str(exc), cleanup_confirmed=True)
        except CleanupFailure:
            await save(status="failed", reason_code="cleanup_unconfirmed", cleanup_confirmed=False)
        except SetupFailure as exc:
            await save(status="failed", reason_code=exc.code, cleanup_confirmed=True)
        except (EvidenceRejected, ProcessLimit):
            await save(
                status="failed", reason_code="runner_output_rejected", cleanup_confirmed=True
            )
        except TimeoutError:
            await save(status="timed_out", reason_code="execution_deadline", cleanup_confirmed=True)
        except asyncio.CancelledError:
            await save(status="cancelled", reason_code="user_cancelled", cleanup_confirmed=True)
        except Exception:
            await save(status="failed", reason_code="worker_error", cleanup_confirmed=False)
        finally:
            if private_source is not None:
                private_source.discard()
            credentials = None
            if attempt.cleanup_confirmed:
                await durable_write(self.store.release_worker, attempt.attempt_id)
