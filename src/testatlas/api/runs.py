"""Authenticated single-owner run planning. No execution is enabled here."""

import asyncio
import secrets
import sqlite3
import time
from datetime import UTC, datetime
from html import escape
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, ConfigDict, Field

from testatlas.api.artifact_files import artifact_response, load_artifact
from testatlas.api.evidence_downloads import grant_service
from testatlas.api.schemas import RepositoryInspectRequest
from testatlas.domain.dashboard import DashboardTestCase, ModuleTestSummary, TestStatus
from testatlas.domain.execution import ExecutionAttempt
from testatlas.domain.execution_job import ExecutionJob, QueueExecutionRequest
from testatlas.domain.modules import discover_repository_modules
from testatlas.domain.preflight import PreflightAttempt
from testatlas.domain.queue_health import QueueHealth
from testatlas.domain.repository import parse_github_repository_url
from testatlas.domain.run_plan import SavedRunPlan
from testatlas.domain.test_credentials import TestCredentials, required_secrets
from testatlas.domain.workspace_status import EvidenceCapacity, WorkspaceStatus
from testatlas.services.evidence_storage import (
    MAX_EVIDENCE_LIMIT_BYTES,
    MIN_EVIDENCE_LIMIT_BYTES,
    EvidenceStorage,
    StoragePolicyChanged,
)
from testatlas.services.execution_jobs import ExecutionJobStore, QueueFull
from testatlas.services.failure_explanations import build_failure_report, compatible_ranking
from testatlas.services.github_metadata import (
    GitHubRateLimited,
    GitHubUpstreamUnavailable,
    RepositoryUnavailable,
)
from testatlas.services.preflight import PreflightBusy
from testatlas.services.queue_health import QueueHealthStore
from testatlas.services.run_store import RunPlanStore
from testatlas.services.setup_inference import infer_repository_setup
from testatlas.services.smoke_suite import build_run_plan, export_smoke_bundle
from testatlas.services.worker_tasks import durable_write
from testatlas.services.workspace_status import (
    ObservationStore,
    read_capacity,
    read_dashboard_details,
    read_queue,
    workspace_status,
)
from testatlas.web.dashboard import render_dashboard
from testatlas.web.evidence_inventory import evidence_inventory
from testatlas.web.evidence_storage import storage_page
from testatlas.web.execution_comparisons import history_html
from testatlas.web.execution_report import report_link
from testatlas.web.failure_explanations import render_failure_explanation
from testatlas.web.private_access import private_run_access
from testatlas.web.source_planning import SCRIPT, render_source_panel
from testatlas.web.workspace import (
    document,
    guide_page,
    home_page,
    inventory_panel,
    outcome_card,
    run_header,
    setup_details,
    test_manifest,
    workers_page,
)
from testatlas.web.workspace_script import SCRIPT as WORKSPACE_SCRIPT

_auth = HTTPBasic(auto_error=False)


def require_run_access(
    request: Request,
    credentials: Annotated[HTTPBasicCredentials | None, Depends(_auth)],
) -> None:
    origin = request.headers.get("origin")
    if request.method not in {"GET", "HEAD", "OPTIONS"} and (
        (origin is not None and origin != str(request.base_url).rstrip("/"))
        or request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "Cross-origin run changes are not allowed.")
    token = request.app.state.run_access_token
    if token is None:
        raise HTTPException(503, "Run planning is disabled; configure a private run access token.")
    if credentials is None:
        raise HTTPException(401, "Sign in to view runs.", headers={"WWW-Authenticate": "Basic"})
    valid_user = secrets.compare_digest(credentials.username.encode(), b"testatlas")
    valid_password = secrets.compare_digest(
        credentials.password.encode(), token.get_secret_value().encode()
    )
    if not (valid_user and valid_password):
        raise HTTPException(401, "Invalid credentials.", headers={"WWW-Authenticate": "Basic"})


router = APIRouter(dependencies=[Depends(require_run_access)], tags=["runs"])


def _store(request: Request) -> RunPlanStore:
    return request.app.state.run_plan_store


async def _get(request: Request, run_id: UUID) -> SavedRunPlan:
    plan = await asyncio.to_thread(_store(request).get, run_id)
    if plan is None:
        raise HTTPException(404, "Run not found.")
    return plan


@router.get("/api/v1/runs/workspace/status", response_model=WorkspaceStatus)
async def workspace_diagnostics(request: Request):
    try:
        health, capacity = await asyncio.gather(
            asyncio.to_thread(read_queue, _store(request).path),
            asyncio.to_thread(read_capacity, _store(request).path),
        )
        preflight, execution = (
            request.app.state.preflight_service,
            request.app.state.execution_service,
        )
        return workspace_status(
            health,
            capacity,
            preflight=preflight.backend is not None and preflight.policy is not None,
            execution=execution.backend is not None and execution.policy is not None,
            sharing=request.app.state.artifact_grants is not None,
        )
    except (sqlite3.Error, OSError, ValueError, TypeError):
        raise HTTPException(
            503, "Workspace diagnostics unavailable. Inspect storage and retry."
        ) from None


@router.get("/api/v1/runs/planning.js", include_in_schema=False)
async def planning_script() -> Response:
    return Response(
        SCRIPT,
        media_type="application/javascript",
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/api/v1/runs", response_model=SavedRunPlan, status_code=201)
async def create_run(payload: RepositoryInspectRequest, request: Request) -> SavedRunPlan:
    try:
        repository = parse_github_repository_url(payload.repository_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    client = request.app.state.github_metadata_client
    try:
        async with asyncio.timeout(request.app.state.github_total_timeout_seconds):
            metadata = await client.inspect(repository)
            snapshot = await client.inspect_setup(repository, metadata.default_branch)
            paths = await client.list_commit_files(repository, snapshot.commit_sha)
    except TimeoutError as exc:
        raise HTTPException(504, "Run planning exceeded the time limit.") from exc
    except RepositoryUnavailable as exc:
        raise HTTPException(404, str(exc)) from exc
    except GitHubRateLimited as exc:
        raise HTTPException(503, str(exc)) from exc
    except GitHubUpstreamUnavailable as exc:
        raise HTTPException(502, str(exc)) from exc
    inventory = discover_repository_modules(repository, snapshot.commit_sha, paths)
    try:
        plan = build_run_plan(uuid4(), inventory, infer_repository_setup(snapshot))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    await asyncio.to_thread(_store(request).save, plan)
    return plan


@router.get("/api/v1/runs/workspace.js", include_in_schema=False)
async def workspace_script() -> Response:
    return Response(
        WORKSPACE_SCRIPT,
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/v1/runs", response_model=list[SavedRunPlan])
async def list_runs(request: Request) -> list[SavedRunPlan]:
    return (await paginated_runs(request, limit=50, before=None)).items


class RunPlanPage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    items: list[SavedRunPlan] = Field(max_length=50)
    next_before: UUID | None


@router.get("/api/v1/runs/page", response_model=RunPlanPage)
async def paginated_runs(
    request: Request, limit: int = Query(default=50, ge=1, le=50), before: UUID | None = None
):
    try:
        plans, next_before = await asyncio.to_thread(
            ObservationStore(_store(request).path).list_page, limit=limit, before=before
        )
        return RunPlanPage(items=plans, next_before=next_before)
    except LookupError:
        raise HTTPException(404, "Saved run cursor not found. Return to the latest runs.") from None
    except (ValueError, TypeError):
        raise HTTPException(409, "Stored run history requires review.") from None
    except (sqlite3.Error, OSError):
        raise HTTPException(
            503, "Saved run history unavailable. Inspect storage and retry."
        ) from None


@router.get("/api/v1/runs/{run_id}", response_model=SavedRunPlan)
async def get_run(run_id: UUID, request: Request) -> SavedRunPlan:
    return await _get(request, run_id)


@router.get("/api/v1/runs/{run_id}/bundle")
async def get_bundle(run_id: UUID, request: Request) -> Response:
    plan = await _get(request, run_id)
    bundle = await asyncio.to_thread(export_smoke_bundle, plan)
    return Response(
        bundle,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="testatlas-{run_id}.zip"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def _page(html: str) -> HTMLResponse:
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                "form-action 'self'; frame-ancestors 'none'; script-src 'self'; "
                "connect-src 'self'; img-src 'self'"
            ),
        },
    )


@router.get("/dashboard/runs", response_class=HTMLResponse, include_in_schema=False)
async def runs_page(request: Request, before: UUID | None = None) -> HTMLResponse:
    page = await paginated_runs(request, limit=50, before=before)
    try:
        executions = await asyncio.gather(
            *(
                asyncio.to_thread(
                    ObservationStore(_store(request).path).latest_execution, plan.run_id
                )
                for plan in page.items
            )
        )
        if any(
            execution is not None
            and (
                execution.run_id != plan.run_id or execution.commit_sha != plan.inventory.commit_sha
            )
            for plan, execution in zip(page.items, executions, strict=True)
        ):
            raise ValueError("Execution identity mismatch")
    except (ValueError, TypeError):
        raise HTTPException(409, "Stored run history requires review.") from None
    except (sqlite3.Error, OSError):
        raise HTTPException(
            503, "Saved run history unavailable. Inspect storage and retry."
        ) from None
    return _page(home_page(page.items, executions, before=before, next_before=page.next_before))


@router.get("/dashboard/storage", response_class=HTMLResponse, include_in_schema=False)
async def storage_dashboard(request: Request):
    try:
        capacity = EvidenceCapacity.model_validate(
            await asyncio.to_thread(read_capacity, _store(request).path)
        )
    except (sqlite3.Error, OSError, ValueError, TypeError):
        raise HTTPException(
            503, "Evidence storage status unavailable. Inspect storage and retry."
        ) from None
    return _page(storage_page(capacity))


@router.get("/dashboard/workers", response_class=HTMLResponse, include_in_schema=False)
async def worker_dashboard(request: Request):
    diagnostics = await workspace_diagnostics(request)
    try:
        audits, pending = await asyncio.to_thread(read_dashboard_details, _store(request).path)
    except (sqlite3.Error, OSError, ValueError, TypeError):
        raise HTTPException(
            503, "Workspace diagnostics unavailable. Inspect storage and retry."
        ) from None
    return _page(workers_page(diagnostics.queue, audits, pending, diagnostics))


@router.get("/dashboard/guide", response_class=HTMLResponse, include_in_schema=False)
async def workspace_guide():
    return _page(guide_page())


@router.get("/dashboard/runs/{run_id}", response_class=HTMLResponse, include_in_schema=False)
async def run_page(run_id: UUID, request: Request) -> HTMLResponse:
    plan = await _get(request, run_id)
    execution = await asyncio.to_thread(_store(request).latest_execution, run_id)
    outcomes = {outcome.test_id: outcome for outcome in execution.outcomes} if execution else {}
    summaries = []
    for module in () if plan.suite_kind == "discovery" else plan.inventory.modules:
        for kind in ("ui", "api"):
            tests = tuple(
                DashboardTestCase(
                    test_id=test.test_id,
                    title=test.title,
                    status=TestStatus(
                        outcomes[test.test_id].status if test.test_id in outcomes else test.status
                    ),
                )
                for test in plan.tests
                if test.module_id == module.module_id and test.kind == kind
            )
            if tests:
                summaries.append(
                    ModuleTestSummary(
                        module_id=f"{kind}:{tests[0].test_id}",
                        module_name=f"{module.source_path} · {kind.upper()}",
                        tests=tests,
                    )
                )
    blockers = "".join(f"<li>{escape(value)}</li>" for value in plan.setup.blockers)
    limitations = "".join(
        f"<li>{escape(value)}</li>"
        for value in plan.limitations
        if value != "No application was started and no test was executed."
    )
    preflight = await asyncio.to_thread(_store(request).latest_preflight, run_id)
    preflight_html = "<p>Application preflight: not requested.</p>"
    if preflight is not None:
        events = "".join(f"<li>{event.phase}</li>" for event in preflight.events)
        preflight_html = (
            f"<h3>Application preflight: {preflight.status}</h3>"
            f"<p>Reason: {preflight.reason_code or 'none'}. "
            f"Cleanup confirmed: {str(preflight.cleanup_confirmed).lower()}.</p>"
            f"<ol>{events}</ol><p>A ready preflight means temporary readiness was observed; "
            "its container has been removed. Preflight itself does not execute smoke tests.</p>"
        )
    execution_html = "<p>No verified test execution results yet.</p>"
    if execution is not None:
        execution_html = (
            f"<h3>{'Browser inspection' if plan.suite_kind == 'discovery' else 'Test execution'}: "
            f"{execution.status}</h3>"
            f"<p>Reason: {execution.reason_code or 'none'}. "
            f"Cleanup confirmed: {str(execution.cleanup_confirmed).lower()}.</p>"
        )
        execution_html += report_link(run_id, execution.attempt_id)
        purge = await asyncio.to_thread(_store(request).artifact_purge, execution.attempt_id)
        display_execution = execution.model_copy(update={"artifacts": ()}) if purge else execution
        definitions = {test.test_id: test for test in plan.tests}
        for outcome in execution.outcomes:
            test = definitions[outcome.test_id]
            execution_html += outcome_card(test, outcome, display_execution, run_id)
        execution_html += evidence_inventory(
            execution,
            configured=request.app.state.artifact_grants is not None,
            purged=bool(purge),
        )
    if execution is not None:
        try:
            report = build_failure_report(plan, execution)
            ranking = await asyncio.to_thread(
                _store(request).get_failure_ranking, run_id, execution.attempt_id
            )
            execution_html += render_failure_explanation(
                report,
                compatible_ranking(report, ranking),
                request.app.state.provider_registry,
                purged=bool(purge),
            )
        except ValueError:
            execution_html += (
                "<p>Explanation unavailable: stored execution identity needs review.</p>"
            )
    execution_label = (
        (execution.status if execution.outcomes else "no verified results")
        if execution
        else "not run"
    )
    controls = (
        f'<section class="panel" id="execute" data-execution-run="{run_id}" '
        f'data-active="{str(execution is not None and execution.status == "running").lower()}">'
        "<h2>Execute saved tests</h2><p>Hosted execution requires a configured dedicated worker. "
        "Otherwise the run records a blocker.</p>"
        '<p><a href="/dashboard/workers#diagnostics">'
        "Check execution configuration and evidence capacity</a></p>"
    )
    if request.app.state.execution_service.backend is None:
        controls += (
            '<p class="callout warning">Immediate execution is not configured in this API. '
            "Configure the execution backend, or queue a supported public credential-free run. "
            "Starting here records a blocker.</p>"
        )
    if execution is not None and execution.status == "running":
        controls += '<button data-execution-action="cancel">Cancel execution</button>'
    else:
        names = sorted(required_secrets(plan))
        api_tests = [case for case in plan.tests if case.kind == "api"]
        if names or api_tests:
            controls += (
                "<details data-test-credentials>"
                "<summary>Test credentials for this execution</summary>"
                "<p>Use disposable test accounts and tokens only. The target application receives "
                "these values. They are used for this execution only; "
                "supply them again for reruns. "
                "Screenshots, traces, response bodies and detailed failure text are omitted when "
                "credentials are supplied.</p>"
            )
            for name in names:
                controls += (
                    f'<label>{escape(name)} <input type="password" autocomplete="off" '
                    f'data-secret-ref="{escape(name)}" maxlength="4096" required></label>'
                )
            for case in api_tests:
                requirement = "Required" if case.requires_bearer else "Optional"
                required = "required" if case.requires_bearer else ""
                controls += (
                    f"<label>{requirement} bearer token: {escape(case.title)} "
                    f'<input type="password" autocomplete="off" data-api-bearer="{case.test_id}" '
                    f'maxlength="4096" {required}></label>'
                )
            controls += (
                '<p><label><input type="checkbox" data-allow-test-credentials required> '
                "I reviewed these tests and authorize sending these test credentials to the "
                "isolated application.</label></p></details>"
            )
        controls += '<button data-execution-action="start">Start isolated execution</button>'
    controls += '<p role="status" aria-live="polite"></p></section>'
    jobs = await asyncio.to_thread(ExecutionJobStore(_store(request)).list_recent, run_id)
    queue_health = await asyncio.to_thread(QueueHealthStore(_store(request)).snapshot)
    controls += (
        f'<section class="panel" data-queue-run="{run_id}" '
        f'data-pending="{str(any(job.status in {"queued", "running"} for job in jobs)).lower()}">'
        "<h2>Background execution queue</h2><p>Pending requests survive restarts. "
        "A dedicated queue worker must be running. An interrupted execution keeps its cleanup "
        "lock and is not automatically retried.</p>"
        f"<p>Queue dispatch: <strong>{queue_health.dispatch_state}</strong>. "
        f"{escape(queue_health.explanation)}</p>"
        f"<p>Consumers reporting recently: {queue_health.consumers_reporting}. "
        f"Worker slot: {queue_health.worker_slot}. Owner contact: {queue_health.owner_contact}.</p>"
        f"<p>Observed at: {queue_health.observed_at.isoformat()}. "
        f"Clock warning: {str(queue_health.clock_warning).lower()}.</p>"
    )
    if plan.repository_access == "private":
        controls += "<p>Private runs require immediate execution with a fresh GitHub token.</p>"
    elif not required_secrets(plan) and not any(case.requires_bearer for case in plan.tests):
        controls += (
            '<button data-queue-action="enqueue">Queue saved tests without credentials</button>'
        )
    else:
        controls += "<p>This run needs credentials; use immediate execution above.</p>"
    for job in jobs:
        controls += (
            f"<p>Job {job.job_id}: {job.status}. "
            f"Cancel requested: {str(job.cancel_requested).lower()}. "
            f"Reason: {escape(job.reason_code or 'none')}."
        )
        if job.attempt_id:
            controls += f" Attempt: {job.attempt_id}."
        if job.status in {"queued", "running"} and not job.cancel_requested:
            controls += (
                f' <button data-queue-action="cancel" data-job-id="{job.job_id}">'
                "Request cancellation</button>"
            )
        controls += "</p>"
    controls += '<p role="status" aria-live="polite"></p></section>'
    if plan.suite_kind == "discovery":
        controls += (
            f'<p>Browser inspection of <a href="/dashboard/runs/{plan.discovery_origin}">'
            "the source run</a>. Inspection pages are not functional tests. "
            "A successful snapshot does not prove complete application hydration or coverage.</p>"
        )
        if (
            execution is not None
            and execution.status == "succeeded"
            and execution.cleanup_confirmed
        ):
            controls += (
                f'<section><button data-browser-import="{run_id}" '
                f'data-attempt-id="{execution.attempt_id}">'
                "Draft tests from browser evidence</button>"
                '<p role="status" aria-live="polite"></p></section>'
            )
    else:
        controls += (
            '<section class="panel"><h2>Discover live browser inputs</h2>'
            "<p>Create an inspection run for JavaScript-rendered fields. It starts no app until "
            "you run it. Private inspection starts immediately using the supplied GitHub token. "
            "No fields are filled or submitted during inspection.</p>"
            f'<form data-browser-plan="{run_id}"><label>Paths (up to three, separated by commas) '
            '<input name="paths" value="/"></label> '
            "<button>Create browser discovery run</button>"
            '<p role="status" aria-live="polite"></p></form></section>'
        )
    origin_html = ""
    if plan.compilation is not None:
        origin_html = (
            f'<p>Reviewed {plan.suite_kind} run derived from <a href="/dashboard/runs/'
            f'{plan.compilation.source_run_id}">source run</a>. '
            f"Analysis: {plan.compilation.analysis_id}.</p>"
        )
        for test in plan.tests:
            provenance = test.provenance
            origin_html += (
                f"<p>{escape(test.title)} · Evidence: "
                f'<a href="{escape(provenance.source_url, quote=True)}">'
                f"{escape(provenance.source_path)}</a> · {escape(provenance.locator)} · "
                f"Content SHA-256: {provenance.content_sha256}</p>"
            )
    details = (
        f'<section class="panel" id="overview"><h2>Run overview</h2>'
        f"<p>Suite: {plan.suite_kind}.</p>{origin_html}"
        f"<p>Commit: {plan.inventory.commit_sha} · Execution: "
        f"{execution_label}</p>"
        f"<p>Setup: {plan.setup.status}. Discovered modules: {len(plan.inventory.modules)}. "
        "Only selected executable tests count toward results; other modules remain uncovered.</p>"
        + "".join(
            f"<p>Dependency: Redis {escape(service.version)} "
            "(ephemeral, within the application sandbox).</p>"
            for service in plan.setup.services
        )
        + f"<ul>{blockers}</ul><details><summary>Scope and limitations</summary>"
        f"<ul>{limitations}</ul></details>"
        + setup_details(plan)
        + f'<a href="/api/v1/runs/{plan.run_id}/bundle">'
        f"Download executable {plan.suite_kind} tests</a>"
        ' · <a href="/dashboard/runs">All runs</a></section>'
    )
    try:
        history = await asyncio.to_thread(_store(request).list_executions, run_id)
        if any(item.commit_sha != plan.inventory.commit_sha for item in history):
            raise ValueError("Execution history commit mismatch")
        history_panel = history_html(plan, history)
    except ValueError:
        history_panel = "<p>Execution history unavailable: stored identity requires review.</p>"
    analysis = await asyncio.to_thread(_store(request).get_analysis, run_id)
    proposals = await asyncio.to_thread(_store(request).get_source_proposals, run_id)
    source_panel = render_source_panel(
        plan, analysis, proposals, request.app.state.provider_registry
    )
    setup_action = "cancel" if preflight and preflight.status == "running" else "start"
    setup_button = "Cancel setup check" if setup_action == "cancel" else "Check application setup"
    setup_panel = (
        f'<section class="panel" data-preflight-run="{run_id}" '
        f'data-active="{str(setup_action == "cancel").lower()}">'
        f"<h2>Application setup</h2>{preflight_html}"
        f'<button type="button" data-preflight-action="{setup_action}">{setup_button}</button>'
        '<p role="status" aria-live="polite"></p></section>'
    )
    phases = "".join(f"<li>{event.phase}</li>" for event in execution.events) if execution else ""
    result_panel = (
        '<section class="panel" id="results"><h2>Results &amp; evidence</h2>'
        f'<ol class="step-list" aria-label="Recorded execution phases">{phases}</ol>'
        f"{execution_html}</section>"
    )
    source_panel = source_panel.replace(
        '<section class="panel"', '<section class="panel" id="planning"', 1
    )
    history_panel = history_panel.replace(
        '<section class="panel"', '<section class="panel" id="history"', 1
    )
    return _page(
        document(
            plan.inventory.repository,
            run_header(plan, execution)
            + private_run_access(plan)
            + details
            + inventory_panel(plan)
            + render_dashboard(summaries, fragment=True)
            + test_manifest(plan)
            + source_panel
            + setup_panel
            + controls
            + result_panel
            + history_panel,
        )
    )


@router.post("/api/v1/runs/{run_id}/preflight", response_model=PreflightAttempt, status_code=202)
async def start_preflight(run_id: UUID, request: Request) -> PreflightAttempt:
    plan = await _get(request, run_id)
    try:
        return await request.app.state.preflight_service.start(plan)
    except PreflightBusy as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/v1/runs/{run_id}/preflight", response_model=PreflightAttempt)
async def get_preflight(run_id: UUID, request: Request) -> PreflightAttempt:
    await _get(request, run_id)
    attempt = await asyncio.to_thread(_store(request).latest_preflight, run_id)
    if attempt is None:
        raise HTTPException(404, "No preflight has been requested.")
    return attempt


@router.post("/api/v1/runs/{run_id}/preflight/cancel")
async def cancel_preflight(run_id: UUID, request: Request) -> dict[str, bool]:
    await _get(request, run_id)
    cancelled = await request.app.state.preflight_service.cancel(run_id)
    if not cancelled:
        raise HTTPException(409, "No active preflight exists on this worker.")
    return {"cancelled": True}


@router.post("/api/v1/runs/{run_id}/executions", response_model=ExecutionAttempt, status_code=202)
async def start_execution(
    run_id: UUID, request: Request, credentials: TestCredentials | None = None
) -> ExecutionAttempt:
    plan = await _get(request, run_id)
    try:
        return await request.app.state.execution_service.start(plan, credentials)
    except PreflightBusy as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "Credentials do not match this run or worker capability.") from exc


@router.get("/api/v1/runs/{run_id}/executions/latest", response_model=ExecutionAttempt)
async def latest_execution(run_id: UUID, request: Request) -> ExecutionAttempt:
    await _get(request, run_id)
    attempt = await asyncio.to_thread(_store(request).latest_execution, run_id)
    if attempt is None:
        raise HTTPException(404, "No execution has been requested.")
    return attempt


@router.get("/api/v1/runs/queue/status", response_model=QueueHealth)
async def queue_status(request: Request):
    return await asyncio.to_thread(QueueHealthStore(_store(request)).snapshot)


@router.post("/api/v1/runs/{run_id}/jobs", response_model=ExecutionJob, status_code=202)
async def enqueue_execution(
    run_id: UUID, request: Request, body: QueueExecutionRequest | None = None
) -> ExecutionJob:
    plan = await _get(request, run_id)
    if plan.repository_access == "private":
        raise HTTPException(409, "Private repository checkout is not configured.")
    try:
        return await asyncio.to_thread(ExecutionJobStore(_store(request)).enqueue, plan)
    except QueueFull as exc:
        raise HTTPException(429, "Execution queue is full; try again after jobs finish.") from exc
    except ValueError as exc:
        raise HTTPException(422, "This saved run cannot be queued without credentials.") from exc


@router.get("/api/v1/runs/{run_id}/jobs", response_model=list[ExecutionJob])
async def list_jobs(run_id: UUID, request: Request):
    await _get(request, run_id)
    return await asyncio.to_thread(ExecutionJobStore(_store(request)).list_recent, run_id)


@router.get("/api/v1/runs/{run_id}/jobs/{job_id}", response_model=ExecutionJob)
async def get_job(run_id: UUID, job_id: UUID, request: Request):
    await _get(request, run_id)
    job = await asyncio.to_thread(ExecutionJobStore(_store(request)).get, run_id, job_id)
    if job is None:
        raise HTTPException(404, "Execution job not found.")
    return job


@router.post("/api/v1/runs/{run_id}/jobs/{job_id}/cancel", response_model=ExecutionJob)
async def cancel_job(run_id: UUID, job_id: UUID, request: Request):
    await _get(request, run_id)
    job = await asyncio.to_thread(ExecutionJobStore(_store(request)).request_cancel, run_id, job_id)
    if job is None:
        raise HTTPException(404, "Execution job not found.")
    return job


@router.post("/api/v1/runs/{run_id}/executions/cancel")
async def cancel_execution(run_id: UUID, request: Request) -> dict[str, bool]:
    await _get(request, run_id)
    if not await request.app.state.execution_service.cancel(run_id):
        raise HTTPException(409, "No active execution exists on this worker.")
    return {"cancelled": True}


@router.get("/api/v1/runs/{run_id}/executions/{attempt_id}/evidence-status")
async def evidence_status(run_id: UUID, attempt_id: UUID, request: Request):
    attempt = await asyncio.to_thread(_store(request).get_execution, run_id, attempt_id)
    if attempt is None:
        raise HTTPException(404, "Execution not found.")
    purge = await asyncio.to_thread(_store(request).artifact_purge, attempt_id)
    return {
        "status": "purged" if purge else "not_purged",
        "artifact_count": len(attempt.artifacts),
        "purge": purge,
    }


@router.get("/api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}")
async def download_artifact(
    run_id: UUID, attempt_id: UUID, artifact_id: str, request: Request
) -> Response:
    artifact, content = await load_artifact(_store(request), run_id, attempt_id, artifact_id)
    return artifact_response(artifact, content)


class EvidenceLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lifetime_seconds: int = Field(default=120, strict=True, ge=30, le=300)


@router.post("/api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}/link")
async def create_evidence_link(
    run_id: UUID, attempt_id: UUID, artifact_id: str, payload: EvidenceLinkRequest, request: Request
):
    service = grant_service(request)
    artifact, _ = await load_artifact(_store(request), run_id, attempt_id, artifact_id)
    token, claims = service.issue(
        run_id, attempt_id, artifact, lifetime_seconds=payload.lifetime_seconds
    )
    await durable_write(request.app.state.artifact_links.register, claims)
    return {
        "link_id": claims.nonce,
        "download_url": "/evidence-download#grant=" + token,
        "expires_at": datetime.fromtimestamp(claims.expires_at, UTC).isoformat(),
        "lifetime_seconds": payload.lifetime_seconds,
    }


async def link_scope(request, run_id, attempt_id, artifact_id):
    # History and revocation still work after evidence purge; neither reads artifact bytes.
    attempt = await asyncio.to_thread(_store(request).get_execution, run_id, attempt_id)
    if attempt is None or not any(a.artifact_id == artifact_id for a in attempt.artifacts):
        raise HTTPException(404, "Artifact not found.")


@router.get("/api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}/links")
async def list_evidence_links(
    run_id: UUID,
    attempt_id: UUID,
    artifact_id: str,
    request: Request,
    before: Annotated[str | None, Query(pattern=r"^[0-9a-f]{32}$")] = None,
):
    service = request.app.state.artifact_grants
    now = int(service.clock() if service is not None else time.time())
    await link_scope(request, run_id, attempt_id, artifact_id)
    try:
        return await asyncio.to_thread(
            request.app.state.artifact_links.list,
            run_id,
            attempt_id,
            artifact_id,
            now=now,
            before=before,
        )
    except KeyError:
        raise HTTPException(404, "Evidence link not found.") from None


@router.post(
    "/api/v1/runs/{run_id}/executions/{attempt_id}/artifacts/{artifact_id}/links/{link_id}/revoke"
)
async def revoke_evidence_link(
    run_id: UUID,
    attempt_id: UUID,
    artifact_id: str,
    link_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")],
    request: Request,
):
    service = request.app.state.artifact_grants
    now = int(service.clock() if service is not None else time.time())
    await link_scope(request, run_id, attempt_id, artifact_id)
    try:
        return await durable_write(
            request.app.state.artifact_links.revoke,
            run_id,
            attempt_id,
            artifact_id,
            link_id,
            now,
        )
    except KeyError:
        raise HTTPException(404, "Evidence link not found.") from None


class EvidenceStorageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit_bytes: int = Field(strict=True, ge=MIN_EVIDENCE_LIMIT_BYTES, le=MAX_EVIDENCE_LIMIT_BYTES)
    expected_revision: int = Field(strict=True, ge=0, le=2**63 - 2)


@router.get("/api/v1/evidence-storage")
async def evidence_storage_status(request: Request):
    return await asyncio.to_thread(EvidenceStorage(_store(request)).snapshot)


@router.post("/api/v1/evidence-storage")
async def configure_evidence_storage(payload: EvidenceStorageRequest, request: Request):
    try:
        return await durable_write(
            EvidenceStorage(_store(request)).update, payload.limit_bytes, payload.expected_revision
        )
    except StoragePolicyChanged:
        raise HTTPException(409, "Evidence storage policy changed; refresh and retry.") from None
